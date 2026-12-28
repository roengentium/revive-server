#!/usr/bin/env python3

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULTS = {
    "server_ip": "192.168.X.XX", # REPLACE WITH YOUR IP
    "api_host": "api.vineapp.com",
    "media_host": "media.vineapp.com",
    "username": "",
    "password": "",
    "session_key": "",
    "last_dir": "",
    "desc_template": "{stem}",
}

CONFIG_PATH = Path(__file__).with_name("uploader_config.json")


def load_config():
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text()))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
    except Exception:
        pass


class UploaderApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Vine Revival Uploader")
        self.geometry("780x640")
        self.minsize(680, 520)
        self.cfg = load_config()
        self.files: list[str] = []
        self._build_ui()
        self._maybe_show_hosts_hint()

    # ─────────────────────────── UI ───────────────────────────
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # ── Server ──
        srv = ttk.LabelFrame(self, text="Server  (hostnames must resolve to your server)")
        srv.pack(fill="x", **pad)

        self.ip_var = tk.StringVar(value=self.cfg["server_ip"])
        self.api_var = tk.StringVar(value=self.cfg["api_host"])
        self.media_var = tk.StringVar(value=self.cfg["media_host"])

        self._row(srv, "Server IP (for reference)", self.ip_var, 0)
        self._row(srv, "API host", self.api_var, 1)
        self._row(srv, "Media host", self.media_var, 2)

        btn_row = ttk.Frame(srv)
        btn_row.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=4)
        ttk.Button(btn_row, text="Test connection", command=self.test_connection).pack(side="left")
        ttk.Button(btn_row, text="Show hosts-file hint", command=self._show_hosts_hint).pack(side="left", padx=6)

        # ── Account ──
        acc = ttk.LabelFrame(self, text="Account")
        acc.pack(fill="x", **pad)

        self.user_var = tk.StringVar(value=self.cfg["username"])
        self.pass_var = tk.StringVar(value=self.cfg["password"])
        self.session_var = tk.StringVar(value=self.cfg["session_key"])

        self._row(acc, "Username", self.user_var, 0)
        self._row(acc, "Password", self.pass_var, 1, show="*")

        sess = ttk.Frame(acc)
        sess.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
        ttk.Button(sess, text="Login / Create session", command=self.do_login).pack(side="left")
        ttk.Label(sess, text="Session key:").pack(side="left", padx=(12, 4))
        ttk.Entry(sess, textvariable=self.session_var, width=42).pack(side="left", fill="x", expand=True)
        acc.columnconfigure(1, weight=1)

        # ── Files ──
        files_f = ttk.LabelFrame(self, text="Videos")
        files_f.pack(fill="both", expand=True, **pad)

        btns = ttk.Frame(files_f)
        btns.pack(fill="x")
        ttk.Button(btns, text="Add files…", command=self.add_files).pack(side="left")
        ttk.Button(btns, text="Add folder…", command=self.add_folder).pack(side="left", padx=4)
        ttk.Button(btns, text="Remove selected", command=self.remove_selected).pack(side="left", padx=4)
        ttk.Button(btns, text="Clear", command=self.clear_files).pack(side="left")

        self.listbox = tk.Listbox(files_f, selectmode="extended", height=8)
        self.listbox.pack(fill="both", expand=True, pady=4)

        desc_f = ttk.Frame(files_f)
        desc_f.pack(fill="x")
        ttk.Label(desc_f, text="Description template:").pack(side="left")
        self.desc_var = tk.StringVar(value=self.cfg.get("desc_template", "{stem}"))
        ttk.Entry(desc_f, textvariable=self.desc_var, width=50).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Label(desc_f, text="{stem}  {name}  {date}").pack(side="left")

        # ── Actions ──
        act = ttk.Frame(self)
        act.pack(fill="x", **pad)
        self.upload_btn = ttk.Button(act, text="Upload all", command=self.start_upload)
        self.upload_btn.pack(side="left")
        self.progress = ttk.Progressbar(act, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=8)
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(act, textvariable=self.status_var).pack(side="left")

        # ── Log ──
        log_f = ttk.LabelFrame(self, text="Log")
        log_f.pack(fill="both", expand=True, **pad)
        self.log = tk.Text(log_f, height=9, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)

    def _row(self, parent, label, var, row, show=None):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=2)
        ttk.Entry(parent, textvariable=var, width=42, show=show).grid(
            row=row, column=1, sticky="ew", padx=6, pady=2
        )
        parent.columnconfigure(1, weight=1)

    # ─────────────────────────── helpers ───────────────────────────
    def log_line(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", f"{datetime.now().strftime('%H:%M:%S')}  {text}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _api(self) -> str:
        return f"https://{self.api_var.get().strip()}"

    def _media(self) -> str:
        return f"https://{self.media_var.get().strip()}"

    def _save(self):
        save_config({
            "server_ip": self.ip_var.get().strip(),
            "api_host": self.api_var.get().strip(),
            "media_host": self.media_var.get().strip(),
            "username": self.user_var.get().strip(),
            "password": self.pass_var.get(),
            "session_key": self.session_var.get().strip(),
            "last_dir": self.cfg.get("last_dir", ""),
            "desc_template": self.desc_var.get(),
        })

    def _hosts_text(self) -> str:
        ip = self.ip_var.get().strip() or "YOUR_SERVER_IP"
        return (
            f"Add these lines to your hosts file (or use your DNS server):\n\n"
            f"{ip}  api.vineapp.com\n"
            f"{ip}  media.vineapp.com\n"
            f"{ip}  config.vineapp.com\n\n"
            "Windows: C:\\Windows\\System32\\drivers\\etc\\hosts\n"
            "macOS/Linux: /etc/hosts"
        )

    def _show_hosts_hint(self):
        messagebox.showinfo("Hosts file / DNS required", self._hosts_text())

    def _maybe_show_hosts_hint(self):
        # only show once if session is empty (first run)
        if not self.session_var.get().strip():
            self.after(400, self._show_hosts_hint)

    # ─────────────────────────── file list ───────────────────────────
    def add_files(self):
        initial = self.cfg.get("last_dir") or None
        paths = filedialog.askopenfilenames(
            title="Choose video files",
            initialdir=initial,
            filetypes=[("Video", "*.mp4 *.mov *.m4v *.avi *.webm"), ("All", "*.*")],
        )
        if paths:
            self.cfg["last_dir"] = str(Path(paths[0]).parent)
            for p in paths:
                if p not in self.files:
                    self.files.append(p)
                    self.listbox.insert("end", Path(p).name)

    def add_folder(self):
        initial = self.cfg.get("last_dir") or None
        folder = filedialog.askdirectory(title="Choose folder of videos", initialdir=initial)
        if not folder:
            return
        self.cfg["last_dir"] = folder
        exts = {".mp4", ".mov", ".m4v", ".avi", ".webm"}
        for p in sorted(Path(folder).iterdir()):
            if p.suffix.lower() in exts and str(p) not in self.files:
                self.files.append(str(p))
                self.listbox.insert("end", p.name)

    def remove_selected(self):
        for i in reversed(self.listbox.curselection()):
            self.listbox.delete(i)
            del self.files[i]

    def clear_files(self):
        self.listbox.delete(0, "end")
        self.files.clear()

    # ─────────────────────────── network ───────────────────────────
    def test_connection(self):
        def worker():
            self.status_var.set("Testing…")
            try:
                r = requests.get(f"{self._api()}/clientflags", verify=False, timeout=8)
                r.raise_for_status()
                self.log_line("[test] API reachable ✓")
                messagebox.showinfo("OK", "API host is reachable.")
            except Exception as e:
                self.log_line(f"[test] FAILED: {e}")
                messagebox.showerror("Connection failed", str(e))
            finally:
                self.status_var.set("Ready")

        threading.Thread(target=worker, daemon=True).start()

    def do_login(self):
        if not self.user_var.get().strip():
            messagebox.showerror("Missing username", "Enter a username first.")
            return

        def worker():
            self.status_var.set("Logging in…")
            try:
                r = requests.post(
                    f"{self._api()}/users/authenticate",
                    data={
                        "username": self.user_var.get().strip(),
                        "password": self.pass_var.get(),
                    },
                    verify=False,
                    timeout=15,
                )
                r.raise_for_status()
                key = r.json()["data"]["key"]
                self.session_var.set(key)
                self.log_line(f"[login] success → session key obtained")
                self._save()
            except Exception as e:
                self.log_line(f"[login] FAILED: {e}")
                messagebox.showerror("Login failed", str(e))
            finally:
                self.status_var.set("Ready")

        threading.Thread(target=worker, daemon=True).start()

    def _make_description(self, path: str) -> str:
        p = Path(path)
        tpl = self.desc_var.get()
        return (
            tpl.replace("{name}", p.name)
            .replace("{stem}", p.stem)
            .replace("{date}", datetime.now().strftime("%Y-%m-%d"))
        )

    def upload_one(self, path: str) -> dict:
        name = Path(path).name
        safe = "".join(c for c in name if c.isalnum() or c in "._-") or "video.mp4"
        session = self.session_var.get().strip()
        if not session:
            raise RuntimeError("No session key – log in first")

        data = Path(path).read_bytes()

        # 1. PUT media
        put = requests.put(
            f"{self._media()}/upload/videos/{safe}",
            data=data,
            headers={
                "vine-session-id": session,
                "Content-Type": "video/mp4",
            },
            verify=False,
            timeout=180,
        )
        put.raise_for_status()
        upload_key = put.headers.get("X-Upload-Key", f"videos/{safe}")

        # 2. Create post
        post = requests.post(
            f"{self._api()}/posts",
            json={
                "videoUrl": upload_key,
                "description": self._make_description(path),
            },
            headers={
                "vine-session-id": session,
                "Content-Type": "application/json",
            },
            verify=False,
            timeout=30,
        )
        post.raise_for_status()
        return post.json()

    def start_upload(self):
        if not self.files:
            messagebox.showerror("No files", "Add at least one video first.")
            return
        if not self.session_var.get().strip():
            messagebox.showerror("Not logged in", "Log in (or paste a session key) first.")
            return

        self._save()
        self.upload_btn.configure(state="disabled")
        self.progress.configure(maximum=len(self.files), value=0)
        self.status_var.set("Uploading…")

        def worker():
            ok = failed = 0
            for i, path in enumerate(list(self.files), 1):
                name = Path(path).name
                self.log_line(f"[{i}/{len(self.files)}] {name} …")
                try:
                    result = self.upload_one(path)
                    pid = result.get("data", {}).get("postId")
                    self.log_line(f"         → postId {pid}")
                    ok += 1
                except Exception as e:
                    self.log_line(f"         FAILED: {e}")
                    failed += 1
                self.progress["value"] = i
                self.status_var.set(f"{i}/{len(self.files)}")

            self.log_line(f"[done] {ok} succeeded, {failed} failed")
            self.upload_btn.configure(state="normal")
            self.status_var.set("Ready")
            if failed:
                messagebox.showwarning("Finished with errors", f"{ok} ok, {failed} failed. See log.")
            else:
                messagebox.showinfo("Done", f"All {ok} uploads succeeded.")

        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    UploaderApp().mainloop()
