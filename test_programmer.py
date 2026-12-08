import unittest

from programmer import BASES, ProgrammerCalculator, calculate, format_value, mask, parse_value


class ProgrammerTests(unittest.TestCase):
    def test_all_bases_and_prefixes(self):
        spellings = dict(HEX="2F4", DEC="756", UDEC="756", OCT="1364",
                         BIN="1011110100", B3="1001000", B32="NK", B36="L0")
        self.assertEqual(set(spellings), set(BASES))
        for mode, text in spellings.items():
            with self.subTest(mode=mode):
                self.assertEqual(format_value(756, mode, 32), text)
                self.assertEqual(parse_value(text, mode), 756)
        self.assertEqual(parse_value(" 0b10_1111 0100 ", "BIN"), 756)
        self.assertEqual(parse_value("−0xFF", "HEX"), -255)
        self.assertEqual(parse_value("0b", "HEX"), 11)
        for mode, text in (("UDEC", "-1"), ("BIN", "102"), ("HEX", "0x"),
                           ("B32", "W"), ("DEC", "1.2"), ("DEC", "9" * 257)):
            with self.subTest(mode=mode, text=text), self.assertRaises(ValueError):
                parse_value(text, mode)

    def test_unsigned_qword_round_trip(self):
        largest = (1 << 64) - 1
        for mode in BASES:
            with self.subTest(mode=mode):
                text = format_value(largest, mode, 64)
                self.assertEqual(parse_value(text, mode) & mask(64), largest)
        self.assertEqual(format_value(largest, "DEC", 64), "-1")
        self.assertEqual(format_value(largest, "UDEC", 64), "18446744073709551615")
        self.assertEqual(format_value(largest, "HEX", 64), "FFFFFFFFFFFFFFFF")

    def test_overflow_and_exact_integer_division(self):
        self.assertEqual(calculate("+", 127, 1, 8), 128)
        self.assertEqual(format_value(128, "DEC", 8), "-128")
        self.assertEqual(calculate("−", 0, 1, 8), 255)
        self.assertEqual(calculate("×", 128, 2, 8), 0)
        self.assertEqual(calculate("÷", (1 << 63) - 1, 3, 64), 3074457345618258602)
        self.assertEqual(format_value(calculate("÷", 249, 3, 8), "DEC", 8), "-2")
        self.assertEqual(format_value(calculate("MOD", 249, 3, 8), "DEC", 8), "-1")
        for operation in ("÷", "MOD"):
            with self.assertRaisesRegex(ValueError, "除数不能为零"):
                calculate(operation, 42, 0, 64)

    def test_masks_and_signed_shifts(self):
        operands = (0b1010, 0b1100, 8)
        for operation, expected in (("AND", 8), ("OR", 14), ("XOR", 6), ("NAND", 247), ("NOR", 241)):
            self.assertEqual(calculate(operation, *operands), expected)
        self.assertEqual(calculate("LSH", 1, 63, 64), 1 << 63)
        self.assertEqual(calculate("LSH", 255, 64, 64), 0)
        self.assertEqual(calculate("RSH", 0xFB, 1, 8), 0xFD)
        self.assertEqual(calculate("RSH", 0xFB, 8, 8), 0xFF)
        with self.assertRaisesRegex(ValueError, "移位位数"):
            calculate("LSH", 1, mask(64), 64)

    def test_calculator_state_and_width_switch(self):
        calc = ProgrammerCalculator()
        calc.set_width(8)
        calc.input_digit("7")
        calc.choose_operator("÷")
        calc.input_digit("0")
        with self.assertRaises(ValueError):
            calc.equals()
        calc.enter(0)  # CE keeps the operation available.
        calc.input_digit("2")
        calc.equals()
        self.assertEqual(calc.value, 3)
        self.assertIsNone(calc.pending)
        calc.set_mode("HEX")
        calc.input_digit("F")
        calc.input_digit("F")
        self.assertEqual(calc.format("DEC"), "-1")
        calc.set_width(64)
        self.assertEqual(calc.value, mask(64))
        calc.flip_bit(63)
        self.assertEqual(calc.format("DEC"), str((1 << 63) - 1))
        calc.set_width(8)
        self.assertEqual(calc.value, 255)
        calc.negate()
        self.assertEqual(calc.value, 1)
        calc.clear()
        self.assertEqual(calc.value, 0)
