#!/usr/bin/env python3
"""Exercise the negotiated host display scheduler against an independent PTY peer."""
import csv
import os
from pathlib import Path
import pty
import runpy
import subprocess
import sys
import time

protocol = runpy.run_path(str(Path(__file__).with_name("test-uart-link.py")))
Peer = protocol["Peer"]
snapshot = protocol["snapshot"]
with (Path(__file__).resolve().parents[1] / "assets/fonts/glyph_map.csv").open() as mapping:
    GLYPHS = {chr(int(row["unicode"][2:], 16)): int(row["glyph_id"], 16)
              for row in csv.DictReader(mapping)}
CHILD = """
import os
import sys
import tty
tty.setraw(0)
os.write(1, b'\\x1b[?25l')
expected = bytes.fromhex(sys.argv[1])
first = sys.stdin.buffer.read(len(expected))
assert first == expected, (first, expected)
os.write(1, b'\\x1b[1;1H' + first[-1:] + '┌⣿♠♥♦♣祥祌☰𱍐😀?'.encode()
         + b'\\x1b[5;3Htesting\\x1b[6;4Hdone')
second = os.read(0, 1)
os.write(1, b'\\x1b[5;3H' + second)
"""


def check(layout, expected_keys, second_key, *, startup_loss=False):
    master, slave = pty.openpty()
    executable = Path(__file__).resolve().parent / "build/superface"
    with subprocess.Popen([executable, "--uart", os.ttyname(slave), "--keyboard", layout,
                           "--", sys.executable, "-c", CHILD, expected_keys.hex()], stderr=subprocess.PIPE) as process:
        try:
            peer = Peer(master)
            kind, session, seq, wanted = peer.read()
            assert kind == 3 and seq == 0 and any(wanted)
            if startup_loss:
                # The line becomes usable only after both extended probes time out.
                assert peer.read() == (3, session, 0, wanted)
                kind, legacy_session, seq, legacy_wanted = peer.read()
                assert kind == 1 and legacy_session != session and seq == 0 and legacy_wanted == wanted
                peer.send(2, legacy_session, 0, bytes([1, 0, 80, 30, 3, 243, 7]) + wanted)
                kind, session, seq, extended_wanted = peer.read()
                assert (kind, seq, extended_wanted) == (3, 0, wanted)
                assert session != legacy_session
            peer.send(2, session, 0, bytes([1, 0, 80, 30, 3, 243, 31]) + wanted)
            time.sleep(.015)
            snapshot(peer, begin=0x18)
            # Set 2 Caps Lock make, repeat, break, ordinary Backspace, and E.
            peer.send(0x20, session, 1, b"\x00\x58\x58\xf0\x58\x66\xf0\x66\x24")
            key_ack = (0x7f, session, 1, b"\x20\x00")
            acked = False
            for _ in range(4):
                first = peer.read()
                if first == key_ack:
                    acked = True
                elif first[0] == 0x17:
                    # The cursor can blink between snapshot completion and key delivery.
                    assert first[3][:2] == bytes(2), first
                    peer.ack(first)
                else:
                    break
            assert acked and first[0] == 0x16 and first[3][:3] == bytes((0, 0, 18)), first
            ids = [int.from_bytes(first[3][i:i+2], "little") for i in range(3, len(first[3]), 3)]
            assert ids == ([expected_keys[-1], *(GLYPHS[c] for c in "┌⣿♠♥♦♣"),
                            GLYPHS["祥"], 0xffff, 0xbfff, 0xffff, GLYPHS["☰"], 0xffff,
                            0x80, 0xffff, 0x80, 0xffff, ord("?")]), ids
            # A crossed key must be ACKed while a display staging request waits.
            peer.send(0x20, session, 2, b"\x00\x2c")
            assert peer.read() == (0x7f, session, 2, b"\x20\x00")
            peer.ack(first)
            for expected_row in (4, 5):
                packet = peer.read()
                assert packet[0] == 0x16 and packet[3][0] == expected_row, packet
                peer.ack(packet)
            commit = peer.read()
            assert commit[0] == 0x17 and len(commit[3]) == 3
            peer.ack(commit)
            latest = peer.read()
            assert latest[0] == 0x16 and latest[3] == bytes((4, 2, 1, ord(second_key), 0, 7)), latest
            peer.ack(latest)
            commit = peer.read()
            assert commit[0] == 0x17
            peer.ack(commit)
            assert process.wait(timeout=3) == 0, process.stderr.read()
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=3)
            os.close(slave)
            os.close(master)


if __name__ == "__main__":
    check("colemak", b"\x7f\x7f\x7ff", "g", startup_loss=True)
    check("qwerty", b"\x7fE", "T")
    print("Negotiated batch after startup loss, both keyboard layouts, Unicode widths and latest-state flush PASS")
