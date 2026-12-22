"""fbshim's answers to a dynamically linked program, read without firmware.

The real shim is built with a file prefix (FBSHIM_ROOT) and preloaded into a dynamic
probe that runs on the image's mipsel glibc under qemu-user. The probe opens the
guest paths below that prefix, as the shim's guest programs open them at /.
"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
SYSROOT = '/usr/mipsel-linux-gnu'
EAGAIN = 11  # MIPS
EVENT = bytes(16)  # one input_event record


class ShimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.shim = cls.root / 'fbshim.so'
        cls.probe = cls.root / 'shimprobe'
        # As build_shims.sh, without its nan2008 stamp: the image's glibc is legacy NaN.
        subprocess.run(['mipsel-linux-gnu-gcc', '-shared', '-fPIC', '-mabi=32', '-march=mips32r2', '-nostdlib',
                        f'-DFBSHIM_ROOT="{cls.root}"', '-o', str(cls.shim),
                        str(REPO / 'emulator/shims/fbshim.c')], check=True)
        subprocess.run(['mipsel-linux-gnu-gcc', '-O1', '-o', str(cls.probe),
                        str(REPO / 'emulator/tests/guest/shimprobe.c'), '-ldl'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        for name in ('dev/input/event0', 'dev/input/event1', 'dev/sgm41513', 'dev/aw35615', 'dev/gpio',
                     'dev/jz_adc_aux_1', 'emu/charging', 'plain'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'')
        self.marker('usb-power-supported', '1')
        self.marker('usb-connected', '1')
        self.marker('charger-control', '1')
        self.marker('charge-screen', '0')
        self.marker('power-key', '1')
        self.marker('power-request', '0')

    def marker(self, name, text):
        (self.root / 'emu' / name).write_text(text)

    def run_probe(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith('QEMU_')}
        result = subprocess.run(['qemu-mipsel-static', '-L', SYSROOT, '-E', f'LD_PRELOAD={self.shim}',
                                 str(self.probe), args[0], str(self.root), *args[1:]],
                                capture_output=True, text=True, env=env)
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stdout)
        return result.stdout

    def reads(self, path, mode):
        """[(result, errno, milliseconds)] of each read from the start of path to its end."""
        return [(int(n), int(errno), float(took)) for n, errno, took in
                (line.split()[1::2] for line in self.run_probe('read', path, mode).splitlines())]

    def test_nonblocking_input_reader_gets_eagain_at_the_end(self):
        """evdev's answer: V2.73's app supervisor takes a 0 for a dead key device."""
        for path in ('/dev/input/event0', '/dev/input/event1'):
            with self.subTest(path=path):
                self.assertEqual([read[:2] for read in self.reads(path, 'nonblock')], [(-1, EAGAIN)])

    def test_blocking_input_reader_still_gets_eof(self):
        for path in ('/dev/input/event0', '/dev/input/event1'):
            with self.subTest(path=path):
                self.assertEqual([read[:2] for read in self.reads(path, 'block')], [(0, 0)])

    def test_queued_events_come_first(self):
        (self.root / 'dev/input/event0').write_bytes(EVENT * 2)
        reads = self.reads('/dev/input/event0', 'nonblock')
        self.assertEqual([read[:2] for read in reads], [(32, 0), (-1, EAGAIN)])
        self.assertLess(reads[0][2], 4.9, 'no wait while events are queued')

    def test_other_files_keep_eof(self):
        self.assertEqual([read[:2] for read in self.reads('/plain', 'nonblock')], [(0, 0)])

    def test_empty_key_reads_wait_five_ms_either_way(self):
        """In place of evdev's blocking read, and of poll(), which a regular file never lets wait."""
        for mode in ('block', 'nonblock'):
            with self.subTest(mode=mode):
                self.assertGreaterEqual(self.reads('/dev/input/event0', mode)[0][2], 4.9)

    def test_touch_reads_get_no_wait(self):
        took = min(self.reads('/dev/input/event1', 'nonblock')[0][2] for _ in range(3))
        self.assertLess(took, 4.9)

    def power_path(self):
        return dict(line.split() for line in self.run_probe('power').splitlines())

    def test_app_supervisor_power_path(self):
        """mq_player --app ... y: sink role, charging off, the input state, charging on, exit."""
        self.assertEqual(self.power_path(), {
            'adc-enable': '0', 'sink': '0', 'charge-off': '0', 'cloexec': '0', 'role-bytes': '1', 'role': '1',
            'adc-bytes': '4', 'adc': '600', 'charge-on': '0', 'otg-on': '-1', 'adc-disable': '0'})
        self.assertEqual((self.root / 'emu/charging').read_text(), '1')  # the last request: on
        self.marker('usb-connected', '0')
        self.assertEqual(self.power_path()['adc'], '0')

    def test_without_the_capability_charger_requests_fail_as_before(self):
        self.marker('charger-control', '0')
        lines = self.power_path()
        self.assertEqual((lines['charge-off'], lines['charge-on'], lines['adc-disable']), ('-1', '-1', '-1'))
        self.assertEqual((lines['adc-enable'], lines['sink'], lines['role']), ('0', '0', '1'))  # usb_power
        self.assertEqual((self.root / 'emu/charging').read_bytes(), b'')


    def charge_path(self):
        return dict(line.split() for line in self.run_probe('charge').splitlines())

    def test_charging_screen_reads_the_charger_byte_and_the_power_key(self):
        """charge_anim takes a charger only from a read returning 0 with the byte 1, as the
        player's driver answers; pe31 is the power key, active low (charge_screen capability)."""
        self.marker('charge-screen', '1')
        self.assertEqual(self.charge_path(), {'role-bytes': '0', 'role': '1', 'pe31': '1'})
        self.marker('power-key', '0')
        self.assertEqual(self.charge_path()['pe31'], '0')
        (self.root / 'emu/power-key').unlink()
        self.assertEqual(self.charge_path()['pe31'], '1')   # released without a marker
        self.assertEqual(self.power_path()['role-bytes'], '0')   # the app supervisor ignores the count

    def test_without_the_charging_screen_the_answers_stay(self):
        self.marker('power-key', '0')
        self.assertEqual(self.charge_path(), {'role-bytes': '1', 'role': '1', 'pe31': '-1'})

    def test_reboot_publishes_a_restart_or_a_power_off(self):
        """`reboot -f` (RB_AUTOBOOT) asks for a restart; `poweroff -f` and `halt -f` for a power-off.
        As the kernel's, the call does not return while the guest is being stopped."""
        for command, expected in (('1234567', b'r'), ('4321fedc', b'1'), ('cdef0123', b'1')):
            with self.subTest(command=command):
                self.marker('power-request', '0')
                self.assertEqual(self.run_probe('reboot', command).split(), ['returned', '0'])
                self.assertEqual((self.root / 'emu/power-request').read_bytes(), expected)


if __name__ == '__main__':
    unittest.main()
