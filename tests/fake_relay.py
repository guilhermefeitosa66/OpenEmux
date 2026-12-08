"""A relay server on loopback that speaks the RetroArch tunnel protocol (issue 1210).

It follows libretro/netplay-tunnel-server where the tests depend on it: a
session per ``RATS`` + zero id, a joiner held until the host links it with
``RATL``, a connection naming an unknown session or joiner closed at once,
and the joiners dropped with their session. The test drives the rest by
hand: ``ping``, ``send_raw`` to the host's control connection, ``drop``.
"""

import os
import socket
import threading
import time

MAGIC = 4
ID = 12


def _read_exact(sock, size):
    data = b""
    while len(data) < size:
        try:
            chunk = sock.recv(size - len(data))
        except OSError:
            return None
        if not chunk:
            return None
        data += chunk
    return data


def _pipe(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    for sock in (source, target):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class FakeRelay:
    def __init__(self):
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.address = self._listener.getsockname()
        self.owners = {}  # session id -> control socket
        self.pending = {}  # joiner id -> (socket, session id)
        self.pongs = {}  # session id -> pings answered
        self.from_owner = {}  # session id -> unknown bytes the host sent
        self._lock = threading.Lock()
        self._sockets = []
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self._listener.close()
        for sock in list(self._sockets):
            try:
                sock.close()
            except OSError:
                pass

    # -- driving it from a test ---------------------------------------------------------
    def ping(self, session_id):
        self.owners[session_id].sendall(b"RATP")

    def send_raw(self, session_id, data):
        self.owners[session_id].sendall(data)

    def drop(self, session_id):
        self.owners[session_id].shutdown(socket.SHUT_RDWR)

    def wait_for(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    # -- the server ---------------------------------------------------------------------
    def _accept(self):
        while True:
            try:
                conn, _addr = self._listener.accept()
            except OSError:
                return
            self._sockets.append(conn)
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        head = _read_exact(conn, MAGIC + ID)
        if head is None:
            conn.close()
            return
        magic, unique = head[:MAGIC], head[MAGIC:]
        if magic == b"RATS" and unique == bytes(ID):
            self._owner(conn)
        elif magic == b"RATS":
            self._joiner(conn, unique)
        elif magic == b"RATL":
            self._link(conn, unique)
        else:
            conn.close()

    def _owner(self, conn):
        session_id = os.urandom(ID)
        with self._lock:
            self.owners[session_id] = conn
            self.pongs[session_id] = 0
            self.from_owner[session_id] = b""
        conn.sendall(b"RATS" + session_id)
        while True:
            magic = _read_exact(conn, MAGIC)
            if magic is None:
                break
            if magic == b"RATP":
                self.pongs[session_id] += 1
            else:
                self.from_owner[session_id] += magic
        with self._lock:
            del self.owners[session_id]
            gone = [jid for jid, (_s, sid) in self.pending.items() if sid == session_id]
            for jid in gone:
                self.pending.pop(jid)[0].close()
        conn.close()

    def _joiner(self, conn, session_id):
        with self._lock:
            owner = self.owners.get(session_id)
            if owner is None:
                conn.close()
                return
            joiner_id = os.urandom(ID)
            self.pending[joiner_id] = (conn, session_id)
        try:
            owner.sendall(b"RATL" + joiner_id)
        except OSError:
            conn.close()

    def _link(self, conn, joiner_id):
        with self._lock:
            entry = self.pending.pop(joiner_id, None)
        if entry is None:
            conn.close()
            return
        joiner = entry[0]
        threading.Thread(target=_pipe, args=(joiner, conn), daemon=True).start()
        threading.Thread(target=_pipe, args=(conn, joiner), daemon=True).start()
