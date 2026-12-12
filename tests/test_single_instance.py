import socket
import threading
import time
import unittest
from unittest.mock import patch

from services.single_instance import notify_existing, start_listener, try_acquire


class SingleInstanceTests(unittest.TestCase):
    def make_server(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.settimeout(0.05)
        server.bind(("127.0.0.1", 0))
        server.listen(5)
        self.addCleanup(server.close)
        return server

    def start(self, server, callback):
        listener = start_listener(server, callback)

        def stop():
            server.close()
            listener.join(2)
            self.assertFalse(listener.is_alive(), "listener did not stop after socket close")

        self.addCleanup(stop)
        return listener

    def test_idle_timeouts_do_not_stop_listener_and_multiple_clients_work(self):
        server = self.make_server()
        shown = threading.Event()
        calls = []

        def callback():
            calls.append(threading.get_ident())
            shown.set()

        listener = self.start(server, callback)
        time.sleep(0.2)
        self.assertTrue(listener.is_alive())
        for _ in range(2):
            shown.clear()
            with patch("services.single_instance.LOCK_PORT", server.getsockname()[1]):
                self.assertTrue(notify_existing())
            self.assertTrue(shown.wait(1))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(thread != threading.get_ident() for thread in calls))

    def test_split_show_command_and_invalid_client_do_not_break_listener(self):
        server = self.make_server()
        shown = threading.Event()
        self.start(server, shown.set)
        address = server.getsockname()
        with socket.create_connection(address, timeout=1) as client:
            client.sendall(b"no")
        with socket.create_connection(address, timeout=1) as client:
            client.sendall(b"sh")
            time.sleep(0.05)
            client.sendall(b"ow")
            self.assertTrue(shown.wait(1))
            self.assertEqual(client.recv(1), b"")

    def test_stalled_client_is_closed_and_next_client_is_handled(self):
        server = self.make_server()
        shown = threading.Event()
        self.start(server, shown.set)
        with socket.create_connection(server.getsockname(), timeout=2) as client:
            self.assertEqual(client.recv(1), b"")
        with socket.create_connection(server.getsockname(), timeout=1) as client:
            client.sendall(b"show")
        self.assertTrue(shown.wait(1))

    def test_callback_failure_does_not_stop_listener(self):
        server = self.make_server()
        shown = threading.Event()
        calls = []

        def callback():
            calls.append(True)
            if len(calls) == 1:
                raise RuntimeError("test callback")
            shown.set()

        listener = self.start(server, callback)
        for _ in range(2):
            with socket.create_connection(server.getsockname(), timeout=1) as client:
                client.sendall(b"show")
        self.assertTrue(shown.wait(1))
        self.assertTrue(listener.is_alive())

    def test_acquire_uses_exclusive_random_port_and_rejects_second_instance(self):
        with patch("services.single_instance.LOCK_PORT", 0):
            first, lock = try_acquire()
        self.assertTrue(first)
        self.addCleanup(lock.close)
        with patch("services.single_instance.LOCK_PORT", lock.getsockname()[1]):
            second, other = try_acquire()
        self.assertFalse(second)
        self.assertIsNone(other)

    def test_notify_returns_false_when_random_port_has_no_listener(self):
        server = self.make_server()
        port = server.getsockname()[1]
        server.close()
        with patch("services.single_instance.LOCK_PORT", port):
            self.assertFalse(notify_existing())


if __name__ == "__main__":
    unittest.main()
