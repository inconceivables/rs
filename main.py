# Release 2026-12-30: web-console QR rebind with hot session reload
import copy
import logging
import os
import re
import signal
import sys
import threading
import time
import traceback
import urllib3
import questionary

from wx_video_sdk import WXVideoClient, WXVideoAssistant, AppConfig
from wx_video_sdk.utils import (
    is_dev,
    mkdir_if_not_exist,
    setLoggingDefaultConfig,
    install_ssl_cert,
)

# Disable SSL warnings
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

CACHES_DIR = "./caches/"
# Above this count, warn about rate limits. Nothing is blocked.
RECOMMENDED_ACCOUNT_LIMIT = 8


class App:
    """Run several video-channel accounts at the same time in one window."""

    def __init__(self):
        self.config_path = "./config_test.toml" if is_dev() else "./config.toml"
        self.config = AppConfig.load_from_toml(self.config_path)
        self.assistants = []
        self.threads = []
        self._stopping = False
        self._config_mtime = os.path.getmtime(self.config_path) if os.path.exists(self.config_path) else 0.0
        self._cache_mtimes = {}

        # Setup logging
        setLoggingDefaultConfig()
        level = 15 if self.config.run_config.verbose_logging == 1 else logging.INFO
        logging.getLogger().setLevel(level)
        self._tag_logs_with_account()

        # Signal handling
        signal.signal(signal.SIGINT, self.handle_exit)
        signal.signal(signal.SIGTERM, self.handle_exit)

    @staticmethod
    def _tag_logs_with_account():
        """Each account runs in its own named thread, so threadName identifies it."""
        formatter = logging.Formatter("[%(asctime)s] [%(threadName)s] [%(levelname)s] %(message)s")
        for handler in logging.getLogger().handlers:
            handler.setFormatter(formatter)

    @staticmethod
    def _list_cached_accounts():
        mkdir_if_not_exist(CACHES_DIR)
        return sorted(f for f in os.listdir(CACHES_DIR) if f.endswith(".json"))

    def handle_exit(self, sig, frame):
        if self._stopping:
            return
        self._stopping = True
        logging.info("Terminating gracefully for all accounts...")
        for assistant in self.assistants:
            try:
                assistant.stop()
            except Exception as e:
                logging.error("Failed to stop an account loop: %s", e)
        sys.exit(0)

    @staticmethod
    def _bind_new_account():
        """Blocking QR-code binding for one new account."""
        client = WXVideoClient(cache_file_path=None)
        if client.login_with_qrcode():
            logging.info("Account bound: %s", client.nick_name)
            return True
        logging.warning("QR login was cancelled or expired.")
        return False

    def select_accounts(self):
        """Ask which cached accounts to run, optionally binding new ones first."""
        cached = self._list_cached_accounts()

        add_now = True if not cached else questionary.confirm(
            "Bind a new account by QR code before starting?", default=False
        ).ask()
        if add_now is None:
            return None
        if add_now:
            while True:
                logging.info("QR code will be saved to ./login_qrcode.png - open it and scan with WeChat")
                self._bind_new_account()
                more = questionary.confirm("Bind another account?", default=False).ask()
                if not more:
                    break
            cached = self._list_cached_accounts()

        if not cached:
            logging.info("No account available. Nothing to run.")
            return None
        if len(cached) == 1:
            return cached

        selected = questionary.checkbox(
            "Select accounts to run at the same time (space to toggle, enter to start):",
            choices=[questionary.Choice(title=f, checked=True) for f in cached],
        ).ask()
        return selected or None

    @staticmethod
    def _safe_dir_name(name):
        cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name or "account").strip(" .")
        return cleaned[:60] or "account"

    def _account_config(self, nickname, fallback):
        """Give each account its own data-export directory to avoid file clashes."""
        cfg = copy.deepcopy(self.config)
        name = self._safe_dir_name(nickname or os.path.splitext(fallback)[0])
        cfg.data_export.export_path = os.path.join(self.config.data_export.export_path, name)
        return cfg

    def _login_all(self, selected):
        """Log in sequentially; QR fallback is interactive so it cannot be parallel."""
        sessions = []
        for filename in selected:
            client = WXVideoClient(cache_file_path=os.path.join(CACHES_DIR, filename))
            try:
                ok = client.login()
            except Exception as e:
                logging.error("Login failed for %s: %s", filename, e)
                continue
            if not ok:
                logging.error("Login cancelled or expired for %s, skipping.", filename)
                continue
            sessions.append((client, filename))
        return sessions

    def _reload_config_if_changed(self):
        """Apply config.toml changes immediately, without restarting or re-logging in."""
        try:
            mtime = os.path.getmtime(self.config_path)
        except OSError:
            return
        if mtime == self._config_mtime:
            return
        self._config_mtime = mtime
        try:
            new_config = AppConfig.load_from_toml(self.config_path)
        except Exception as e:
            logging.error("Config reload failed (keeping previous values): %s", e)
            return

        self.config = new_config
        logging.getLogger().setLevel(15 if new_config.run_config.verbose_logging == 1 else logging.INFO)
        for assistant in self.assistants:
            cfg = copy.deepcopy(new_config)
            # Keep this account's isolated export directory.
            cfg.data_export.export_path = assistant.config.data_export.export_path
            assistant.config = cfg
            # Reset task timers so new intervals take effect right away.
            assistant.last_task_time = {}
        logging.info("Config reloaded from %s; applied to %d account(s)", self.config_path, len(self.assistants))

    def _reload_sessions_if_changed(self):
        """Apply refreshed login credentials written by the web console rebind flow."""
        for assistant in self.assistants:
            filename = getattr(assistant, "cache_file", None)
            if not filename:
                continue
            path = os.path.join(CACHES_DIR, filename)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            prev = self._cache_mtimes.get(filename)
            self._cache_mtimes[filename] = mtime
            if prev is None or mtime == prev:
                continue
            fresh = WXVideoClient(cache_file_path=path)
            try:
                if not fresh.login_with_cache():
                    raise RuntimeError("no cached session")
            except Exception as exc:
                logging.warning("Failed to reload login session for %s: %s", filename, exc)
                continue
            client = assistant.client
            client.cookie = fresh.cookie
            client.res_cookies = fresh.res_cookies
            client.login_cookie = fresh.login_cookie
            client.finder_username = fresh.finder_username
            client.uin = fresh.uin
            client.nick_name = fresh.nick_name
            client.cache_handler = fresh.cache_handler
            logging.info("Reloaded login session for %s from %s", client.nick_name, filename)

    def run(self):
        install_ssl_cert()

        selected = self.select_accounts()
        if selected is None:
            logging.info("Login cancelled.")
            return

        sessions = self._login_all(selected)
        if not sessions:
            logging.error("No account logged in successfully.")
            return

        if len(sessions) > RECOMMENDED_ACCOUNT_LIMIT:
            logging.warning(
                "Running %d accounts at once; keep task intervals unchanged to avoid rate limits.",
                len(sessions),
            )

        for client, filename in sessions:
            cfg = self._account_config(client.nick_name, filename)
            assistant = WXVideoAssistant(client, cfg)
            assistant.cache_file = filename
            try:
                self._cache_mtimes[filename] = os.path.getmtime(os.path.join(CACHES_DIR, filename))
            except OSError:
                pass
            self.assistants.append(assistant)
            thread = threading.Thread(
                target=assistant.start_loop,
                name=client.nick_name or os.path.splitext(filename)[0],
                daemon=True,
            )
            self.threads.append(thread)
            thread.start()
            logging.info("Started account: %s", client.nick_name)

        logging.info("Running %d account(s) in this window. Press Ctrl+C to stop all.", len(sessions))
        try:
            while any(t.is_alive() for t in self.threads):
                time.sleep(1)
                self._reload_config_if_changed()
                self._reload_sessions_if_changed()
        except KeyboardInterrupt:
            self.handle_exit(signal.SIGINT, None)
        logging.info("All account loops stopped.")


def main():
    # Handle dev mode flag without global argparse side effects
    if "-d" in sys.argv:
        os.environ["WX_SDK_DEV"] = "1"

    try:
        App().run()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logging.error(f"Application crashed: {e}")
        logging.error(traceback.format_exc())
        input("Press any key to exit...")
        sys.exit(1)


if __name__ == "__main__":
    main()
