#!/usr/bin/env python3
"""notify-jay, run as a program against stand-ins for the mail server,
Telegram and journald. Nothing leaves the machine and the real journal, state
and configuration are never touched.

  python3 -B tests/test_notify_jay.py              everything, about a minute
  python3 -B tests/test_notify_jay.py Queue        one class
  python3 -B tests/test_notify_jay.py --parallel   each test in its own process, 15 s
"""
import base64
import contextlib
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import signal
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

if 0 in (os.getuid(), os.geteuid()):
    # As root the script ignores every override below: real mail, real queue.
    sys.exit("run these tests as an ordinary user, not as root")

SCRIPT = Path(__file__).resolve().parents[1] / "host/root/usr/local/bin/notify-jay"
TOKEN = "123456:SECRET-token"
PASSWORD = "SECRET-password"
CHAT = "4242424242"


class SMTP(socketserver.StreamRequestHandler):
    def say(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        try:
            self.talk()
        except (OSError, ssl.SSLError):
            pass                                # the client was killed or refused us

    def talk(self):
        server = self.server
        server.connections += 1
        if server.hang:
            time.sleep(server.hang)
            return
        if server.refuse:
            self.say("421 go away")
            return
        self.say("220 test")
        while line := self.rfile.readline().decode().strip():
            verb = line.upper().split()[0]
            if verb == "EHLO":
                self.say("250-test")
                self.say("250-AUTH PLAIN LOGIN CRAM-MD5")
                self.say("250 STARTTLS")
            elif verb == "STARTTLS":
                self.say("220 go")
                self.request = server.tls.wrap_socket(self.request, server_side=True)
                self.rfile, self.wfile = self.request.makefile("rb"), self.request.makefile("wb", 0)
            elif verb == "AUTH":
                server.logins.append(base64.b64decode(line.split()[-1]).decode())
                time.sleep(server.slow_login)
                # A server that repeats the credentials must not leak them.
                self.say("235 ok" if server.login_ok else f"535 5.7.8 no: {line}")
            elif verb == "DATA":
                self.say("354 go")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += self.rfile.readline()
                if server.reject and server.reject in data.decode():
                    self.say("552 too big")
                    continue
                server.got.append(data.decode())
                self.say("250 ok")
            elif verb == "QUIT":
                self.say("500 what?" if server.bad_quit else "221 bye")
                return
            else:
                self.say("250 ok")


class Telegram(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.server.hang:
            time.sleep(self.server.hang)
            return
        if self.server.refuse:
            self.send_response(self.server.refuse if self.server.refuse > 1 else 401)
            self.end_headers()
            return
        self.server.got.append((self.path, body))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *args):
        pass


def serve(cls, handler):
    server = cls(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server.got, server.refuse, server.hang = [], False, 0
    server.connections, server.logins, server.login_ok = 0, [], True
    server.reject, server.bad_quit, server.slow_login = "", False, 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="notify-jay-test.")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.queue = self.state / ".queue"
        self.smtp = serve(socketserver.ThreadingTCPServer, SMTP)
        self.telegram = serve(http.server.ThreadingHTTPServer, Telegram)
        for server in (self.smtp, self.telegram):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.log = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.log.bind(str(self.root / "journal"))
        self.addCleanup(self.log.close)
        self.entries, self.log_lock, done = [], threading.Lock(), threading.Event()
        # Emptied all the time, as journald does: its queue can be as short as
        # ten messages, and then each further one waits half a second.
        reader = threading.Thread(target=lambda: [self.drain() for _ in iter(lambda: done.wait(0.02), True)])
        reader.start()
        self.addCleanup(reader.join)
        self.addCleanup(done.set)
        (self.root / "token").write_text(TOKEN + "\n")
        (self.root / "chat").write_text(CHAT)
        self.queue.mkdir(parents=True)
        (self.state / ".flushed").touch()       # as if the timer runs here
        self.conf()

    def popen(self, *args, env=None):
        env = {"PATH": os.environ["PATH"], "NOTIFY_JAY_CONF": str(self.root / "conf"),
               "NOTIFY_JAY_STATE": str(self.state), "NOTIFY_JAY_JOURNAL": str(self.root / "journal"),
               **(env or {})}
        return subprocess.Popen([str(SCRIPT), *args], env=env, stdin=subprocess.DEVNULL,
                                start_new_session=True)

    def wait_for(self, condition):
        for _ in range(200):
            if condition():
                return
            time.sleep(0.05)
        self.fail("nothing happened")

    def tls(self, name="mail.example.org"):
        """Give the mail server a certificate for NAME and a password."""
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-days", "1", "-subj", f"/CN={name}", "-addext", f"subjectAltName=DNS:{name}",
                        "-keyout", self.root / "key", "-out", self.root / "cert"], check=True, capture_output=True)
        self.smtp.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.smtp.tls.load_cert_chain(self.root / "cert", self.root / "key")
        (self.root / "pass").write_text(PASSWORD + "\n")
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/pass\nSMTP_TLS_NAME=mail.example.org\n")
        return {"SSL_CERT_FILE": str(self.root / "cert")}

    def conf(self, mail=True, telegram=True, extra=""):
        text = "# comment\n\n"
        if mail:
            text += ("MAIL_FROM=box@example.org\nMAIL_TO='yair@example.org'\n"
                     f"SMTP_HOST=127.0.0.1\nSMTP_PORT={self.smtp.server_address[1]}\n")
        if telegram:
            text += (f"TELEGRAM_API=http://127.0.0.1:{self.telegram.server_address[1]}\n"
                     f"TELEGRAM_TOKEN_FILE={self.root}/token\nTELEGRAM_CHAT_ID_FILE={self.root}/chat\n")
        (self.root / "conf").write_text(text + extra)

    def run_it(self, *args, stdin=None, env=None, drop=()):
        full = {"PATH": os.environ["PATH"], "HOME": str(self.root),
                "NOTIFY_JAY_CONF": str(self.root / "conf"),
                "NOTIFY_JAY_STATE": str(self.state),
                "NOTIFY_JAY_JOURNAL": str(self.root / "journal"), **(env or {})}
        for name in drop:
            full.pop(name, None)
        kw = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
        done = subprocess.run([str(SCRIPT), *args], env=full, capture_output=True, timeout=50, **kw)
        self.out = (done.stdout + done.stderr).decode()
        return done.returncode

    def journal(self):
        """What was journalled since the last call."""
        self.drain()
        with self.log_lock:
            text, self.entries = "\n".join(self.entries), []
        return text

    def drain(self):
        with self.log_lock, contextlib.suppress(BlockingIOError):
            while True:
                self.entries.append(self.log.recv(1 << 20, socket.MSG_DONTWAIT).decode(errors="replace"))

    def queued(self):
        return sorted(self.queue.glob("*.json")) if self.queue.exists() else []


class Callers(Base):
    """What the callers on the other hosts rely on."""

    def test_mail_with_argument_body_is_silent(self):
        self.assertEqual(self.run_it("disk full", "clean /var"), 0)
        mail, = self.smtp.got
        host = socket.gethostname().split(".")[0]
        self.assertIn(f"Subject: [{host}] disk full", mail)
        self.assertIn("clean /var", mail)
        self.assertEqual(self.out, "")          # smartd calls any output unexpected
        self.assertEqual(self.telegram.got, [])
        self.assertEqual(self.queued(), [])
        self.assertIn("disk full — clean /var", self.journal())

    def test_body_from_stdin(self):
        self.run_it("subject", stdin=b"piped \xff body\n")
        self.assertIn("piped", self.smtp.got[0])

    def test_subject_with_newlines_and_unknown_option_still_arrives(self):
        self.assertEqual(self.run_it("--weird", "x"), 0)
        self.assertEqual(self.run_it("two\nlines", "x"), 0)
        self.assertIn("--weird", self.smtp.got[0])
        self.assertIn("two lines", self.smtp.got[1])

    def test_throttle_counts_what_it_held(self):
        for _ in range(3):
            self.assertEqual(self.run_it("--every", "3600", "--key", "a/b", "s", "b"), 0)
        self.assertEqual(len(self.smtp.got), 1)
        self.assertIn("throttled", self.journal())
        stamp = self.state / "a_b"
        last, held = stamp.read_text().split()
        self.assertEqual(held, "2")
        stamp.write_text(f"{int(last) - 3601}\n{held}\n")
        self.run_it("--every", "3600", "--key", "a/b", "s", "b")
        self.assertIn("2 more of these", self.smtp.got[1].replace("=\r\n", ""))

    def test_a_stamp_from_the_future_does_not_silence(self):
        (self.state / "k").write_text(f"{int(time.time()) + 10**6}\n0\n")
        self.run_it("--every", "3600", "--key", "k", "s", "b")
        self.assertEqual(len(self.smtp.got), 1)

    def test_incomplete_throttle_options_mean_no_throttle(self):
        for args in (["--every", "60"], ["--every", "x", "--key", "k"], ["--key", "k"]):
            self.run_it(*args, "s", "b")
        self.assertEqual(len(self.smtp.got), 3)
        self.assertEqual(self.run_it("--every"), 0)

    def test_no_home(self):
        self.assertEqual(self.run_it("--every", "60", "--key", "k", "s", "b", drop=("HOME",)), 0)
        self.assertEqual(len(self.smtp.got), 1)
        loader = importlib.machinery.SourceFileLoader("notify_jay", str(SCRIPT))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader("notify_jay", loader))
        loader.exec_module(module)
        module.ENV = {}
        with unittest.mock.patch("pwd.getpwuid") as lookup, unittest.mock.patch("os.geteuid", lambda: 77):
            lookup.return_value.pw_name, lookup.return_value.pw_dir = "nut", "/home/of/nut"
            self.assertEqual(module.state_dir(), "/home/of/nut/.local/state/notify-jay")
            lookup.side_effect = KeyError                       # DynamicUser=, in a sandbox
            self.assertEqual(module.state_dir(), "/nonexistent/.local/state/notify-jay")
            self.assertIn("uid 77", module.journal_hint())

    def test_strict_is_about_mail(self):
        """golem's thermal-log and bakkies' domain-watch retry until it is out."""
        self.smtp.refuse = True
        strict = {"NOTIFY_JAY_STRICT": "1"}
        args = ("--every", "3600", "--key", "k", "s", "b")
        for urgent in ((), ("--urgent",)):
            self.assertEqual(self.run_it(*urgent, *args, env=strict), 1)
        self.assertEqual((self.queued(), self.telegram.got), ([], []))
        self.smtp.refuse = False
        self.assertEqual(self.run_it(*args, env=strict), 0)     # the window was given back
        self.assertEqual(self.run_it(*args, env=strict), 0)     # throttled
        self.assertEqual(len(self.smtp.got), 1)
        self.assertIn("2 more of these", self.smtp.got[0].replace("=\r\n", ""))

    def test_sender_override_is_exclusive(self):
        """The other hosts' tests use it, and must never reach a real channel."""
        sender = self.root / "sender"
        sender.write_text('#!/bin/sh\ncat >/dev/null; echo "$@" >>"$CALLS"; exit 1\n')
        sender.chmod(0o755)
        env = {"NOTIFY_JAY_SENDER": str(sender), "CALLS": str(self.root / "calls")}
        for _ in range(2):
            self.assertEqual(self.run_it("--urgent", "--every", "60", "--key", "k", "s", "b", env=env), 0)
        self.assertEqual(len((self.root / "calls").read_text().splitlines()), 2)
        self.assertEqual((self.smtp.got, self.telegram.got, self.queued()), ([], [], []))

    def test_the_recorder_sees_what_kind_of_notice_it_is(self):
        """golem's test of its UPS alerts had to replace notify-jay to see --urgent."""
        sender = self.root / "sender"
        sender.write_text('#!/bin/sh\ncat >/dev/null; echo "$NOTIFY_JAY_KIND $2" >>"$CALLS"\n')
        sender.chmod(0o755)
        env = {"NOTIFY_JAY_SENDER": str(sender), "CALLS": str(self.root / "calls"), "NOTIFY_JAY_KIND": "stale"}
        for args in ((), ("--urgent",), ("--ping", "--from", "engine"), ("--sound", "--ping")):
            self.assertEqual(self.run_it(*args, "s", "b", env=env), 0)
        host = socket.gethostname().split(".")[0]
        self.assertEqual((self.root / "calls").read_text().splitlines(),
                         [f"notice [{host}] s", f"urgent [{host}] s", "ping [engine] s",
                          f"ping-sound [{host}] s"])

    def test_a_stuck_sender_is_killed_with_its_children(self):
        sender = self.root / "sender"
        sender.write_text(f'#!/bin/sh\n(sleep 17; echo late >{self.root}/late)\n')
        sender.chmod(0o755)
        began = time.monotonic()
        self.assertEqual(self.run_it("s", "b", env={"NOTIFY_JAY_SENDER": str(sender)}), 0)
        self.assertLess(time.monotonic() - began, 17)
        time.sleep(3)
        self.assertFalse((self.root / "late").exists())

    def test_closed_output(self):
        for redirect in (">&-", ">&- 2>&-", "<&-", "| true"):
            env = {"PATH": os.environ["PATH"], "NOTIFY_JAY_CONF": str(self.root / "conf"),
                   "NOTIFY_JAY_STATE": str(self.state), "NOTIFY_JAY_JOURNAL": str(self.root / "journal")}
            done = subprocess.run(["bash", "-c", f"set -o pipefail; {SCRIPT} s b {redirect}"], env=env,
                                  capture_output=True)
            self.assertEqual((done.returncode, done.stderr), (0, b""), redirect)
        self.assertEqual(len(self.smtp.got), 4)

    def test_help_sends_nothing(self):
        for option in ("-h", "--help"):
            self.assertEqual(self.run_it(option), 0)
            self.assertIn("OnFailure=notify-jay@%n.service", self.out)
        self.assertEqual((self.smtp.got, self.journal()), ([], ""))


class Channels(Base):
    def test_urgent_uses_both_and_makes_a_sound(self):
        self.run_it("--urgent", "fire", "now")
        self.assertEqual(len(self.smtp.got), 1)
        (path, body), = self.telegram.got
        self.assertEqual(path, f"/bot{TOKEN}/sendMessage")
        self.assertEqual(body["chat_id"], CHAT)
        self.assertFalse(body["disable_notification"])

    def test_telegram_stands_in_for_mail(self):
        self.smtp.refuse = True
        self.run_it("s", "b")
        self.assertTrue(self.telegram.got[0][1]["disable_notification"])
        self.assertEqual(self.queued(), [])
        self.assertIn("mail failed", self.journal())
        self.conf(mail=False)
        self.run_it("s", "b")
        self.assertEqual(len(self.telegram.got), 2)
        self.assertNotIn("mail failed", self.journal())         # absent is not a failure

    def test_telegram_can_be_kept_for_urgent_notices(self):
        self.conf(extra="TELEGRAM_STANDS_IN=no\n")
        self.smtp.refuse = True
        self.run_it("s", "b")
        self.assertEqual((self.telegram.got, len(self.queued())), ([], 1))
        self.run_it("--urgent", "s", "b")
        self.assertEqual(len(self.telegram.got), 1)

    def test_a_ping_is_quiet_and_only_on_the_phone(self):
        for extra in ("", "TELEGRAM_STANDS_IN=no\n"):          # it does not stand in, it was asked for
            self.conf(extra=extra)
            self.assertEqual(self.run_it("--ping", "verdict to give", "link", env={"NOTIFY_JAY_STRICT": "1"}), 0)
        self.assertEqual((len(self.telegram.got), self.smtp.connections, self.queued()), (2, 0, []))
        body = self.telegram.got[0][1]
        self.assertTrue(body["disable_notification"])
        self.assertIn("verdict to give\n\nlink", body["text"])

    def test_a_ping_makes_a_sound_only_when_asked(self):
        """bakkies' tailnet-watch: on the phone with sound, about ten a day, and no mail."""
        for order in (("--ping", "--sound"), ("--sound", "--ping")):
            self.assertEqual(self.run_it(*order, "phone connected", "b"), 0)
        self.assertEqual([body["disable_notification"] for _, body in self.telegram.got], [False, False])
        self.assertEqual((self.smtp.connections, self.queued()), (0, []))
        self.run_it("--sound", "s", "b")                        # alone it changes nothing
        self.assertEqual((len(self.telegram.got), len(self.smtp.got)), (2, 1))
        self.smtp.refuse = True
        self.run_it("--sound", "s", "b")
        self.assertTrue(self.telegram.got[-1][1]["disable_notification"])

    def test_a_ping_comes_now_or_never(self):
        strict = {"NOTIFY_JAY_STRICT": "1"}
        args = ("--ping", "--every", "3600", "--key", "k", "s", "b")
        self.telegram.refuse = True
        self.assertEqual(self.run_it(*args), 0)                 # never fails its caller
        self.assertEqual(self.run_it(*args, env=strict), 1)
        self.assertIn("ping lost, it is not sent later (see above)", self.journal())
        self.telegram.refuse = False
        self.run_it("--flush")
        self.assertEqual((self.telegram.got, self.queued()), ([], []))
        self.assertEqual(self.run_it(*args, env=strict), 0)     # the window was given back
        self.assertEqual(self.run_it(*args, env=strict), 2)     # throttled: not sent, and nothing is wrong
        self.assertEqual(self.run_it(*args), 0)
        self.assertEqual((len(self.telegram.got), self.smtp.connections), (1, 0))

    def test_a_host_without_a_bot_does_not_claim_a_ping(self):
        self.conf(telegram=False)
        self.assertEqual(self.run_it("--ping", "s", "b", env={"NOTIFY_JAY_STRICT": "1"}), 1)
        self.assertIn("has no usable bot", self.journal())
        self.conf()
        (self.root / "token").unlink()
        self.assertEqual(self.run_it("--ping", "s", "b", env={"NOTIFY_JAY_STRICT": "1"}), 1)
        self.assertEqual((self.smtp.connections, self.telegram.got, self.queued()), (0, [], []))

    def own_bot(self, **kw):
        (self.root / "engine").write_text("777:SECRET-engine\n")
        self.conf(extra=f"TELEGRAM_TOKEN_FILE.engine={self.root}/engine\n", **kw)

    def bots(self):
        return [path.removeprefix("/bot").removesuffix("/sendMessage") for path, _ in self.telegram.got]

    def test_a_source_with_its_own_bot_uses_it(self):
        """Engine's messages in Engine's chat, from any host; fizik's in its host's."""
        self.own_bot()
        self.run_it("--ping", "--from", "engine", "verdict", "b")
        self.run_it("--urgent", "--from", "engine", "landing failed", "b")
        self.run_it("--ping", "--from", "fizik", "due today", "b")
        self.run_it("--ping", "disk", "b")
        self.assertEqual(self.bots(), ["777:SECRET-engine"] * 2 + [TOKEN] * 2)
        self.assertEqual({body["chat_id"] for _, body in self.telegram.got}, {CHAT})
        self.assertEqual(len(self.smtp.got), 1)
        self.assertNotIn("not a known", self.journal())

    def test_a_queued_notice_keeps_its_bot(self):
        self.own_bot()
        self.smtp.refuse = self.telegram.refuse = True
        self.run_it("--urgent", "--from", "engine", "s", "b")
        self.telegram.refuse = False
        self.run_it("--flush")
        self.assertEqual((self.bots(), self.queued()), (["777:SECRET-engine"], []))

    def test_an_unusable_own_bot_is_replaced_by_the_hosts(self):
        self.own_bot()
        for spoil in (lambda p: p.chmod(0), lambda p: p.unlink(), lambda p: p.write_text("\n"),
                      lambda p: p.write_bytes(b"\xff")):
            spoil(self.root / "engine")
            self.assertEqual(self.run_it("--ping", "--from", "engine", "s", "b", env={"NOTIFY_JAY_STRICT": "1"}), 0)
            self.assertIn("engine's own bot cannot be used", self.journal())
            self.assertEqual(self.run_it("--check"), 1)
            self.assertIn("its own is not usable", self.out)
            self.assertIn("ping: ready", self.out.splitlines())
        self.assertEqual(self.bots(), [TOKEN] * 4)

    def test_an_own_bots_token_stays_secret(self):
        self.own_bot()
        self.assertEqual(self.run_it("--check"), 0)
        self.assertIn("telegram from engine: its own bot", self.out)
        seen = self.out
        self.telegram.server_close()
        self.telegram.shutdown()
        self.run_it("--ping", "--from", "engine", "s", "b")
        seen += self.out + self.journal()
        self.assertIn("telegram failed", seen)
        self.assertNotIn("SECRET", seen)

    def test_a_ping_stays_a_ping_with_urgent(self):
        for order in (("--ping", "--urgent"), ("--urgent", "--ping")):
            self.run_it(*order, "s", "b")
            self.assertIn("only a ping", self.journal())
        self.assertTrue(all(body["disable_notification"] for _, body in self.telegram.got))
        self.telegram.refuse = True
        self.run_it("--ping", "--urgent", "s", "b")
        self.assertEqual((len(self.telegram.got), self.smtp.connections, self.queued()), (2, 0, []))

    def test_a_notice_can_name_another_source_than_the_host(self):
        host = socket.gethostname().split(".")[0]
        self.run_it("--urgent", "--from", "engine", "landing failed", "b")
        self.assertIn("Subject: [engine] landing failed", self.smtp.got[0])
        self.assertIn(f"From: {host} <", self.smtp.got[0])      # the host can still be seen
        self.assertTrue(self.telegram.got[0][1]["text"].startswith("[engine] landing failed"))
        for name, prefix in (("", host), ("a]\nb: [c", "a b: c"), ("x" * 60, "x" * 39 + "…")):
            self.run_it("--ping", "--from", name, "s", "b")
            self.assertTrue(self.telegram.got[-1][1]["text"].startswith(f"[{prefix}] s\n"), prefix)

    def test_missing_password_file_means_no_mail_yet(self):
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/none\n")
        self.run_it("s", "b")
        self.assertEqual((len(self.smtp.got), len(self.telegram.got)), (0, 1))
        self.assertNotIn("mail failed", self.journal())

    def test_long_body_fits_telegram_and_keeps_both_ends(self):
        self.conf(mail=False)
        self.run_it("😀" * 3000, stdin=("START " + "😀" * 90000 + " END").encode())
        text = self.telegram.got[0][1]["text"]
        self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 4096)
        self.assertIn("START", text)
        self.assertTrue(text.endswith("END"))

    def test_servers_that_hang_do_not_hold_the_caller(self):
        self.smtp.hang = self.telegram.hang = 40
        began = time.monotonic()
        self.assertEqual(self.run_it("s", "b"), 0)
        self.assertLess(time.monotonic() - began, 17)           # ups-notify gives it 20
        self.assertEqual(len(self.queued()), 1)

    def test_nothing_is_sent_after_its_time(self):
        self.smtp.hang = 10.5                   # answers, but after mail's 9 s
        self.run_it("s", "b")
        self.assertEqual((len(self.telegram.got), self.smtp.got, self.queued()), (1, [], []))

    def test_an_accepted_mail_counts_whatever_happens_to_quit(self):
        self.smtp.bad_quit = True
        self.run_it("s", "b")
        self.assertEqual((len(self.smtp.got), self.telegram.got, self.queued()), (1, [], []))

    def test_password_goes_only_to_the_right_server(self):
        env = self.tls("someone-else.example.net")
        self.run_it("s", "b", env=env)
        self.assertEqual((self.smtp.logins, len(self.telegram.got)), ([], 1))
        self.assertIn("certificate", self.journal())
        env = self.tls()
        self.run_it("s", "b", env=env)
        self.assertEqual(self.smtp.logins, [f"\0box@example.org\0{PASSWORD}"])
        self.assertEqual(len(self.smtp.got), 1)

    def test_a_refused_login_is_not_repeated(self):
        env = self.tls()
        self.smtp.login_ok = False
        self.telegram.refuse = True
        for n in range(3):
            self.run_it(f"s{n}", "b", env=env)
        self.run_it("--flush", env=env)
        self.assertEqual(len(self.smtp.logins), 1)
        self.assertEqual(self.run_it("--check"), 1)
        self.assertIn("the server refused the password", self.out)
        self.telegram.refuse = False
        self.run_it("--flush", env=env)
        self.assertEqual((len(self.telegram.got), self.queued(), len(self.smtp.logins)), (3, [], 1))
        self.assertIn("tried again after a week, or as soon as that file changes", self.telegram.got[0][1]["text"])
        mark = self.state / ".mail-refused"                     # and that is what it does
        when, stamp = mark.read_text().split()
        mark.write_text(f"{int(when) - 8 * 86400} {stamp}")
        self.run_it("s", "b", env=env)
        self.assertEqual(len(self.smtp.logins), 2)
        self.smtp.login_ok = True
        (self.root / "pass").write_text(PASSWORD)               # a new password file
        self.run_it("s", "b", env=env)
        self.assertEqual(len(self.smtp.got), 1)

    def test_refusals_at_the_same_moment_are_one_login(self):
        """Ten units failing at boot must not get the host banned."""
        env = self.tls()
        self.smtp.login_ok, self.smtp.slow_login = False, 0.5
        children = [self.popen(f"n{n}", "b", env=env) for n in range(10)]
        self.assertEqual([c.wait() for c in children], [0] * 10)
        self.assertEqual((len(self.smtp.logins), len(self.telegram.got)), (1, 10))

    def test_password_replaced_during_a_refused_login(self):
        env = self.tls()
        self.smtp.login_ok, self.smtp.slow_login = False, 1
        child = self.popen("s", "b", env=env)
        self.wait_for(lambda: self.smtp.logins)
        (self.root / "new").write_text("the right one")
        os.replace(self.root / "new", self.root / "pass")
        child.wait()
        self.smtp.login_ok = True
        self.run_it("s", "b", env=env)
        self.assertEqual((len(self.smtp.logins), len(self.smtp.got)), (2, 1))

    def test_long_subjects_can_be_mailed(self):
        self.conf(telegram=False)
        for subject in ("x" * 301, "word " * 200, "é" * 400):
            self.assertEqual(self.run_it(subject, "b", env={"NOTIFY_JAY_STRICT": "1"}), 0, subject[:9])
        self.assertEqual(len(self.smtp.got), 3)

    def test_no_channel_at_all_is_journal_only(self):
        self.conf(mail=False, telegram=False)
        self.assertEqual(self.run_it("s", "b"), 0)
        self.assertEqual(self.queued(), [])
        self.assertIn("s — b", self.journal())


class Queue(Base):
    def test_unsent_notice_is_queued_then_sent_once(self):
        self.smtp.refuse = self.telegram.refuse = True
        self.assertEqual(self.run_it("--every", "3600", "--key", "k", "lost?", "body"), 0)
        waiting, = self.queued()
        self.assertEqual(waiting.stat().st_mode & 0o777, 0o600)
        self.run_it("--flush")
        self.assertEqual(len(self.queued()), 1)
        self.smtp.refuse = False
        self.run_it("--flush")
        self.run_it("--flush")
        mail, = self.smtp.got
        self.assertIn("lost?", mail)
        self.assertIn("Delayed: this happened at", mail)
        self.assertEqual(self.queued(), [])
        self.run_it("--every", "3600", "--key", "k", "lost?", "body")
        self.assertEqual(len(self.smtp.got), 1)                 # queued counted as told

    def test_the_source_survives_the_queue(self):
        self.smtp.refuse = self.telegram.refuse = True
        self.run_it("--from", "engine", "named", "b")
        self.run_it("older", "b")
        old = self.queued()[1]                                  # as the version before --from wrote it
        raw = json.loads(old.read_text())
        del raw["source"], raw["ping"]
        old.write_text(json.dumps(raw))
        self.smtp.refuse = False
        self.run_it("--flush")
        host = socket.gethostname().split(".")[0]
        self.assertEqual([re.search("Subject: (.*)", m)[1].strip() for m in self.smtp.got],
                         ["[engine] named", f"[{host}] older"])

    def test_a_notice_waits_for_the_secret_files(self):
        for name in ("token", "chat"):
            (self.root / name).rename(self.root / f"{name}.later")
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/pass\n")
        self.run_it("early", "b")
        self.run_it("--flush")
        self.assertEqual((len(self.queued()), self.smtp.got), (1, []))
        env = self.tls()
        self.run_it("--flush", env=env)
        self.run_it("--flush", env=env)
        mail, = self.smtp.got
        self.assertIn("early", mail)
        self.assertEqual(self.queued(), [])

    def test_an_account_that_may_not_read_the_secrets_only_journals(self):
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/pass\n")
        (self.root / "pass").write_text(PASSWORD)
        for name in ("pass", "token"):
            (self.root / name).chmod(0)
        self.assertEqual(self.run_it("--every", "60", "--key", "k", "s", "b"), 0)
        self.assertEqual(self.queued(), [])                     # it would wait there for ever
        self.assertIn("may not read", self.journal())
        self.assertEqual(self.run_it("--check"), 1)
        self.assertIn("mail: not usable", self.out)
        (self.root / "token").chmod(0o600)                      # a bot, but only for urgent ones
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/pass\nTELEGRAM_STANDS_IN=no\n")
        self.run_it("--every", "60", "--key", "k", "s", "b")
        self.assertEqual((self.queued(), self.telegram.got), ([], []))
        (self.root / "token").chmod(0)
        (self.root / "shut").mkdir(mode=0)
        self.conf(telegram=False, extra=f"SMTP_PASSWORD_FILE={self.root}/shut/pass\n")
        self.run_it("--every", "60", "--key", "k", "s", "b")
        self.assertEqual(self.queued(), [])
        self.assertIn("may not read", self.journal())
        self.conf(extra=f"SMTP_PASSWORD_FILE={self.root}/pass\n")
        (self.root / "pass").unlink()                           # one of the two may still come
        self.run_it("s", "b")
        self.assertEqual(len(self.queued()), 1)

    def test_retries_carry_the_same_message_id(self):
        self.smtp.reject = "body"
        self.telegram.refuse = True
        self.run_it("s", "body")
        name = self.queued()[0].stem
        self.smtp.reject = ""
        os.utime(self.queued()[0], (0, 0))
        self.run_it("--flush")
        self.assertIn(f"Message-ID: <{name}.notify-jay@example.org>", self.smtp.got[0])

    def test_killed_while_sending_is_not_lost(self):
        self.smtp.hang = 40
        child = self.popen("--every", "3600", "--key", "k", "s", "b")
        self.wait_for(lambda: self.smtp.connections)
        self.run_it("--flush")                                  # must leave it alone
        self.assertEqual((self.telegram.got, len(self.queued())), ([], 1))
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        self.smtp.hang = 0
        self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), self.queued()), (1, []))

    def test_no_timer_means_no_queue_and_no_used_window(self):
        (self.state / ".flushed").unlink()
        self.smtp.refuse = self.telegram.refuse = True
        self.run_it("--every", "3600", "--key", "k", "s", "b")
        self.assertEqual(self.queued(), [])
        self.smtp.refuse = False
        self.run_it("--every", "3600", "--key", "k", "s", "b")
        self.assertIn("1 more of these", self.smtp.got[0].replace("=\r\n", ""))

    def test_a_full_queue_spares_the_one_being_sent(self):
        self.smtp.hang = 40
        child = self.popen("being sent", "b")
        self.wait_for(lambda: self.smtp.connections)
        busy, = self.queued()
        for n in range(104):
            (self.queue / f"{n:03}.json").write_text("garbage")
        os.rename(busy, self.queue / "0.json")                  # the oldest of all
        self.smtp.hang, self.smtp.refuse, self.telegram.refuse = 0, True, True
        self.run_it("newest", "b")
        self.assertEqual(len(self.queued()), 100)
        self.assertTrue((self.queue / "0.json").exists())
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        self.smtp.refuse = False
        self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), self.queued()), (2, []))

    def test_many_at_once(self):
        self.smtp.refuse = self.telegram.refuse = True
        children = [self.popen("--every", "3600", "--key", "same", f"n{n}", "b") for n in range(8)]
        children += [self.popen(f"m{n}", "b") for n in range(8)]
        self.assertEqual([c.wait() for c in children], [0] * 16)
        self.assertEqual(len(self.queued()), 9)
        self.assertEqual((self.state / "same").read_text().split()[1], "7")
        self.smtp.refuse = False
        flushes = [self.popen("--flush") for _ in range(4)]
        [c.wait() for c in flushes]
        self.assertEqual((len(self.smtp.got), self.queued()), (9, []))

    def test_a_file_that_cannot_be_deleted_is_not_sent_again(self):
        self.smtp.refuse = self.telegram.refuse = True
        self.run_it("s", "b")
        self.smtp.refuse = self.telegram.refuse = False
        self.queue.chmod(0o500)
        self.addCleanup(self.queue.chmod, 0o700)
        for _ in range(2):
            self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), self.telegram.got, len(self.queued())), (1, [], 1))
        self.assertIn("cannot delete", self.journal())
        self.queue.chmod(0o700)
        self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), self.queued()), (1, []))

    def test_a_stuck_lock_does_not_hold_the_caller(self):
        import fcntl
        with open(self.state / ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            began = time.monotonic()
            self.assertEqual(self.run_it("--every", "60", "--key", "k", "s", "b"), 0)
            self.assertLess(time.monotonic() - began, 8)
        self.assertEqual(len(self.smtp.got), 1)

    def test_telegrams_no_does_not_delay_mail(self):
        self.smtp.refuse, self.telegram.refuse = True, 400      # offline; bot not started
        self.run_it("s", "b")
        self.run_it("--flush")
        self.smtp.refuse = False
        self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), self.queued()), (1, []))

    def test_unwanted_messages_do_not_block_the_rest(self):
        self.smtp.reject = "BIG"
        self.telegram.refuse = True
        for subject in ("a", "b", "c"):
            self.run_it(subject, "BIG")
        self.smtp.refuse = True
        self.run_it("fine", "small")
        self.smtp.refuse = False
        self.run_it("--flush")
        self.assertEqual((len(self.smtp.got), len(self.queued())), (1, 3))
        before = self.smtp.connections
        self.run_it("--flush")                                  # they wait their turn now
        self.assertEqual(self.smtp.connections, before)

    def test_garbage_and_impossible_times(self):
        (self.queue / "1.json").write_text("garbage")
        for n, when in enumerate(("1e999", "-1e999", '"x"', "1e17")):
            (self.queue / f"2{n}.json").write_text(
                f'{{"id": "i", "subject": "s", "body": "b", "urgent": false, "time": {when}}}')
        self.smtp.refuse = self.telegram.refuse = True
        self.run_it("good", "b")
        self.smtp.refuse = False
        self.assertEqual(self.run_it("--flush"), 0)
        self.assertEqual((len(self.smtp.got), self.queued()), (1, []))

    def test_old_notices_are_given_up(self):
        (self.queue / "1.json").write_text(json.dumps(
            {"id": "i", "subject": "ancient", "body": "", "urgent": False, "time": time.time() - 15 * 86400}))
        self.run_it("--flush")
        self.assertEqual((self.smtp.got, self.queued()), ([], []))
        self.assertIn("gave up", self.journal())


class Safety(Base):
    """Never fails its caller, never leaks."""

    def test_broken_setups_still_exit_zero(self):
        self.conf(extra="nonsense\nUNKNOWN=1\n")
        self.assertEqual(self.run_it("s", "b"), 0)
        self.assertEqual(len(self.smtp.got), 1)
        self.assertIn("not a known KEY=VALUE line", self.journal())
        self.assertEqual(self.run_it("s", "b", env={"NOTIFY_JAY_CONF": "/nonexistent"}), 0)
        self.assertEqual(self.run_it("s", "b", env={"NOTIFY_JAY_STATE": "/proc/no"}), 0)
        self.assertEqual(len(self.smtp.got), 2)                 # no state: still sent
        self.assertNotIn("PRIORITY=3", self.journal().split("no throttle or queue")[1])
        self.assertEqual(self.run_it("s", "b", env={"NOTIFY_JAY_JOURNAL": "/nonexistent"}), 0)

    def test_secrets_stay_out_of_output_and_journal(self):
        env = self.tls()
        self.smtp.login_ok = False
        self.telegram.refuse = True
        seen = ""
        for args in (("--urgent", "s", "b"), ("--check",), ("--flush",)):
            self.run_it(*args, env=env)
            seen += self.out + self.journal()
        self.telegram.server_close()                            # connection refused
        self.run_it("--urgent", "s", "b", env=env)
        seen += self.out + self.journal()
        self.assertIn("telegram failed", seen)
        self.assertIn("mail refused", seen)
        for secret in (TOKEN, PASSWORD, CHAT, base64.b64encode(PASSWORD.encode()).decode()):
            self.assertNotIn(secret, seen)

    def test_check(self):
        self.assertEqual(self.run_it("--check"), 0)
        self.assertIn("mail: ready", self.out)
        self.assertIn("ping: ready", self.out.splitlines())     # Engine looks for this very line
        os.utime(self.state / ".flushed", (0, 0))
        self.assertEqual(self.run_it("--check"), 1)
        self.assertIn("no --flush for over a day", self.out)
        (self.state / ".flushed").touch()
        (self.root / "token").unlink()
        self.assertEqual(self.run_it("--check"), 1)
        self.assertIn("telegram: not usable", self.out)
        self.assertNotIn("ping: ready", self.out)
        self.assertEqual((self.smtp.got, self.telegram.got), ([], []))
        self.conf(mail=False, telegram=False)
        self.assertEqual(self.run_it("--check"), 1)
        self.assertIn("no channel is ready", self.out)

    def test_unit_notice(self):
        """The systemd side is checked live; here, the shape and the throttle."""
        for _ in range(2):
            self.assertEqual(self.run_it("--unit", "no-such-thing@x.service", "--user-unit"), 0)
        mail, = self.smtp.got
        self.assertIn("but nothing shows it:", mail)
        self.assertNotIn("user unit failed:", mail)
        self.assertIn("systemctl --user status no-such-thing@x.service", mail.replace("=\r\n", ""))

    def notifier(self, output_of):
        """The script as a module, with OUTPUT_OF in place of systemd and the journal."""
        loader = importlib.machinery.SourceFileLoader("notifier", str(SCRIPT))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader("notifier", loader))
        loader.exec_module(module)
        module.output_of = output_of
        return module

    def test_unit_notice_says_only_what_is_known(self):
        entry = json.dumps({"UNIT_RESULT": "exit-code", "INVOCATION_ID": "abc"})
        why = json.dumps({"MESSAGE": "why", "_PID": "7", "_COMM": "sh", "__REALTIME_TIMESTAMP": "5000000"})
        for found, lines, shown, subject, inside in (
                (entry, why, "Result=success", "unit failed: x.service", " sh[7]: why\n"),
                (entry, "", "Result=exit-code", "unit failed: x.service", "has nothing about it that"),
                ("", "a line\n", "Result=exit-code", "unit failed: x.service", "about it:\n\na line"),
                ("", "a line\n", "Result=success", "unit reported as failed, but it looks fine: x.service", "the last one went well"),
                ("", "-- No entries --\n", "Result=exit-code", "unit failed: x.service", "has nothing about it that"),
                ("", "", "Result=success\nLoadState=not-found", "unit reported as failed, but nothing shows it: x.service",
                 "does not have this unit loaded"),
                ("", "", "Result=", "unit reported as failed, but nothing shows it: x.service", "does not say how"),
                ("", "", "Id=x.service", "unit reported as failed, but nothing shows it: x.service", "does not say how")):
            def answers(cmd, _limit, found=found, lines=lines, shown=shown):
                if "-r" in cmd:
                    return found
                if "StandardOutput" in cmd:
                    return "append\n"
                return f"LoadState=loaded\n{shown}\n" if "show" in cmd else "" if "--since" in cmd else lines
            title, body, _ = self.notifier(answers).unit_notice("x", False)
            self.assertEqual(title, subject)
            self.assertIn(inside, body)
            self.assertNotIn("No entries", body)
            self.assertIn("(StandardOutput=append)", body)

    def test_last_words_stored_without_their_run(self):
        """What a script prints just before it exits can lose its invocation, and in a user unit its unit."""
        def line(second, message, **fields):
            return {"MESSAGE": message, "SYSLOG_IDENTIFIER": "job", "_PID": "7",
                    "__REALTIME_TIMESTAMP": str(int(1_000_000 * second)), **fields}

        of_run = [line(100, "Started x", INVOCATION_ID="abc", _SYSTEMD_UNIT="init.scope",
                       _SOURCE_REALTIME_TIMESTAMP="98000000"),
                  line(101, "working", _SYSTEMD_INVOCATION_ID="abc", _SYSTEMD_UNIT="x.service"),
                  line(103, "Failed x", INVOCATION_ID="abc", _SYSTEMD_UNIT="init.scope")]
        system = [line(97, "too early", _SYSTEMD_UNIT="x.service"),
                  line(101, "working", _SYSTEMD_INVOCATION_ID="abc", _SYSTEMD_UNIT="x.service"),
                  line(102, "sudo of another run", _SYSTEMD_INVOCATION_ID="old", _SYSTEMD_UNIT="x.service"),
                  line(104, [27, 91, 51, 49, 109, 100, 105, 255, 115, 107, 7], _SYSTEMD_UNIT="x.service"),
                  line(106, "too late", _SYSTEMD_UNIT="x.service")]
        users = [line(102, "a neighbour", _SYSTEMD_USER_UNIT="y.service"),
                 line(102, "a system unit run as me", _SYSTEMD_UNIT="z.service"),
                 line(102, "mine", _SYSTEMD_USER_UNIT="x.service", _SYSTEMD_UNIT="user@1.service"),
                 line(99, "stored before Started"),
                 line(104, "two\nlines")]
        # Restart=: the runs before and after, whose lines lost their run as well
        others = [line(98.2, "Failed x", INVOCATION_ID="old", _SOURCE_REALTIME_TIMESTAMP="97950000"),
                  line(104.6, "Started x", INVOCATION_ID="new", _SOURCE_REALTIME_TIMESTAMP="104400000")]
        others += [{**e, "USER_INVOCATION_ID": e["INVOCATION_ID"]} for e in others]
        system += [line(98.1, "the run before"), line(104.5, "the run after")]
        users += [line(98.1, "the run before"), line(104.5, "the run after")]
        for user, late, wanted in (
                (False, system, ["Started x", "working", "Failed x", "di\ufffdsk"]),
                (True, users, ["stored before Started", "Started x", "working", "mine", "Failed x", "two\n    lines"])):
            asked = []

            def answers(cmd, _limit, late=late, asked=asked):
                if "json" not in cmd:
                    return ""
                if "UNIT=x.service" in cmd or "USER_UNIT=x.service" in cmd:
                    return "".join(json.dumps(e) + "\n" for e in others) if "--since" in cmd else ""
                asked.append(cmd)
                return "".join(json.dumps(e) + "\n" for e in (late if "--since" in cmd else of_run))
            with unittest.mock.patch.dict(os.environ, MONITOR_UNIT="x.service", MONITOR_INVOCATION_ID="abc"):
                _, body, _ = self.notifier(answers).unit_notice("x", user)
            excerpt = body.split("failed run:\n\n")[1].split("\n\nLines with")[0].rstrip("\n")
            self.assertEqual([part.split("]: ", 1)[1] for part in re.split(r"\n(?! )", excerpt)], wanted)
            self.assertEqual("Lines with a ? " in body, user)
            self.assertEqual(body.count(" ? job[7]: "), 2 * user)
            self.assertIn(f"_UID={os.getuid()}" if user else "_SYSTEMD_UNIT=x.service", asked[1])

    def test_waits_for_a_journal_it_may_not_sync(self):
        failed = json.dumps({"MESSAGE": "Failed", "UNIT_RESULT": "exit-code", "USER_INVOCATION_ID": "abc",
                             "__REALTIME_TIMESTAMP": "5000000"})
        for sync, arrives, waits in (("", 0, 0), ("(journalctl failed, exit 1: Permission denied)\n", 3, 4),
                                     ("(journalctl failed, exit 1: Permission denied)\n", 99, 9)):
            slept = []

            def answers(cmd, _limit, sync=sync, arrives=arrives, slept=slept):
                if "--sync" in cmd:
                    return sync
                return failed if "json" in cmd and "--since" not in cmd and len(slept) >= arrives else ""
            module = self.notifier(answers)
            with unittest.mock.patch.dict(os.environ, MONITOR_UNIT="x.service", MONITOR_INVOCATION_ID="abc"), \
                    unittest.mock.patch.object(module.time, "sleep", slept.append), \
                    unittest.mock.patch.object(module.time, "monotonic", lambda slept=slept: sum(slept)):
                _, body, _ = module.unit_notice("x", True)
            self.assertEqual(len(slept), waits)
            self.assertEqual("]: Failed" in body, arrives < 99)

    def test_waits_for_a_run_that_nobody_named(self):
        slept = []

        def failure(name):
            return json.dumps({"MESSAGE": f"Failed {name}", "UNIT_RESULT": name, "USER_INVOCATION_ID": name,
                               "__REALTIME_TIMESTAMP": "5000000"})

        def answers(cmd, _limit):
            if "--sync" in cmd:
                return "(journalctl failed, exit 1: Permission denied)\n"
            if "InvocationID" in cmd:
                return latest + "\n"
            if "json" not in cmd or "--since" in cmd:
                return ""
            if "-r" not in cmd:
                return failure(cmd[-1].split("=")[1])
            return failure("new") if len(slept) >= arrives else before
        module = self.notifier(answers)
        for before, arrives, latest, waits in (
                ("", 2, "new", 3),                      # nothing at first
                (failure("old"), 4, "new", 5),          # an older failure at first, for two seconds
                (failure("old"), 4, "running", 9)):     # and by now it has started again
            slept.clear()
            with unittest.mock.patch.object(module.time, "sleep", slept.append), \
                    unittest.mock.patch.object(module.time, "monotonic", lambda: sum(slept)):
                title, body, _ = module.unit_notice("x", True)
            self.assertIn("user unit failed: ", title)
            self.assertIn("(new)", body)
            self.assertIn("]: Failed new", body)
            self.assertEqual(len(slept), waits)

    def test_a_slow_journal_leaves_time_for_the_excerpt(self):
        """Each question takes 0.8 s, and one that has less time left gets no answer."""
        failure = json.dumps({"MESSAGE": "Failed", "UNIT_RESULT": "exit-code", "USER_INVOCATION_ID": "abc",
                              "__REALTIME_TIMESTAMP": "5000000"})
        why = json.dumps({"MESSAGE": "why", "_PID": "7", "_SYSTEMD_USER_UNIT": "x.service",
                          "__REALTIME_TIMESTAMP": "5000001"})
        for latest, known in (("abc", failure), ("running again", failure), ("", "")):
            clock = [0]

            def answers(cmd, limit, latest=latest, known=known, clock=clock):
                if "--sync" in cmd:
                    return "(journalctl failed, exit 1: Permission denied)\n"
                clock[0] += min(limit, 0.8)
                if limit < 0.8:
                    return f"({cmd[0]} took too long)\n"
                if "json" not in cmd:
                    return latest if "InvocationID" in cmd else ""
                return why if "_TRANSPORT=stdout" in cmd else "" if "--since" in cmd else known
            module = self.notifier(answers)

            def sleep(seconds, clock=clock):
                clock[0] += seconds
            with unittest.mock.patch.object(module.time, "sleep", sleep), \
                    unittest.mock.patch.object(module.time, "monotonic", lambda clock=clock: clock[0]):
                _, body, _ = module.unit_notice("x", True)
            self.assertNotIn("took too long", body)
            self.assertEqual("]: why" in body, bool(known))

    def test_root_says_which_settings_it_ignores(self):
        names = ("NOTIFY_JAY_CONF", "NOTIFY_JAY_STATE", "NOTIFY_JAY_JOURNAL", "NOTIFY_JAY_SENDER")
        with unittest.mock.patch.dict(os.environ, {name: "/nonexistent/x" for name in names}), \
                unittest.mock.patch.object(os, "geteuid", lambda: 0):
            module = self.notifier(None)
        said = []
        module.journal = lambda text, *_: said.append(text)
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(["--help"]), 0)
        for name in names:
            self.assertIn(name, err.getvalue())
            self.assertIn(name, said[0])
        self.assertEqual((module.CONF, module.JOURNAL, module.SENDER),
                         ("/etc/notify-jay/notify-jay.conf", "/run/systemd/journal/socket", None))
        self.assertNotIn("/nonexistent", json.dumps(module.ENV))

    def test_check_connect(self):
        env = self.tls()
        self.assertEqual(self.run_it("--check", "--connect", env=env), 0, self.out)
        self.assertIn("its certificate is valid for mail.example.org", self.out)
        self.assertEqual(self.run_it("--check", "--connect"), 1)        # signed by nobody we trust
        self.assertIn("the mail server cannot be used", self.out)
        self.assertEqual(self.run_it("--check"), 0)                     # which plain --check does not ask
        env = self.tls("other.example.org")
        self.assertEqual(self.run_it("--check", "--connect", env=env), 1)
        self.conf()                                                     # a server without a password
        self.assertEqual(self.run_it("--check", "--connect"), 0, self.out)
        self.assertEqual((self.smtp.got, self.smtp.logins), ([], []))


def parallel():
    from concurrent.futures import ThreadPoolExecutor
    names = [test.id().removeprefix("__main__.") for group in
             unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]) for test in group]

    def run(name):
        return name, subprocess.run([sys.executable, "-B", __file__, name], capture_output=True, text=True)

    with ThreadPoolExecutor(8) as pool:
        failed = [(name, done.stderr) for name, done in pool.map(run, names) if done.returncode]
    for name, output in failed:
        print(f"FAILED {name}\n{output}")
    print(f"{len(names) - len(failed)} of {len(names)} tests passed")
    return bool(failed) or not names


if __name__ == "__main__":
    if sys.argv[1:] == ["--parallel"]:
        sys.exit(parallel())
    unittest.main()
