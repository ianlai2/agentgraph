import unittest

from model import fit, mse

XS = [0.0, 1.0, 2.0, 3.0, 4.0]
YS = [1.0, 3.0, 5.0, 7.0, 9.0]  # y = 2x + 1


class FitTest(unittest.TestCase):
    def test_recovers_the_line(self):
        w, b = fit(XS, YS)
        self.assertAlmostEqual(w, 2.0, places=2)
        self.assertAlmostEqual(b, 1.0, places=2)

    def test_mse_is_zero_on_a_perfect_fit(self):
        self.assertAlmostEqual(mse(XS, YS, 2.0, 1.0), 0.0)


if __name__ == "__main__":
    unittest.main()
