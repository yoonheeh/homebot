import unittest

from receive import matches


class FixtureTest(unittest.TestCase):
    def test_exact_bytes(self):
        for stream, data in [
            ("wheel", b'{"v_left": 1.000000, "v_right": 2.000000}'),
            ("rgb", bytes(range(256)) * 1500),
            ("depth", bytes(reversed(range(256))) * 2400),
        ]:
            with self.subTest(stream=stream):
                self.assertTrue(matches(stream, data))
                self.assertFalse(matches(stream, data[:-1]))
                self.assertFalse(matches(stream, data + b"\0"))
                self.assertFalse(matches(stream, data[:-1] + bytes([data[-1] ^ 1])))


if __name__ == "__main__":
    unittest.main()
