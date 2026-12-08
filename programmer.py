"""Fixed-width integer arithmetic for the programmer calculator."""

import operator
import re


DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASES = {"HEX": 16, "DEC": 10, "UDEC": 10, "OCT": 8, "BIN": 2, "B3": 3, "B32": 32, "B36": 36}
WIDTHS = {"BYTE": 8, "WORD": 16, "DWORD": 32, "QWORD": 64}
PREFIXES = {16: "0X", 8: "0O", 2: "0B"}
OPERATIONS = {
    "+": operator.add, "−": operator.sub, "×": operator.mul,
    "AND": operator.and_, "OR": operator.or_, "XOR": operator.xor,
    "NAND": lambda a, b: ~(a & b), "NOR": lambda a, b: ~(a | b),
}


def mask(bits):
    return (1 << bits) - 1


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def parse_value(text, mode):
    text = re.sub(r"[\s_]", "", text.upper().replace("−", "-"))
    negative = text.startswith("-")
    if negative and mode == "UDEC":
        raise ValueError("无符号十进制需要非负整数")
    text = text.removeprefix("-" if negative else "+")
    base = BASES[mode]
    if base in PREFIXES:
        text = text.removeprefix(PREFIXES[base])
    if not text or any(char not in DIGITS[:base] for char in text):
        raise ValueError(f"请输入有效的 {mode} 整数")
    if len(text) > 256:
        raise ValueError("每次最多输入 256 位数字")
    value = int(text, base)
    return -value if negative else value


def format_value(value, mode, bits):
    value &= mask(bits)
    if mode == "DEC":
        return str(signed(value, bits))
    if mode == "UDEC":
        return str(value)
    base = BASES[mode]
    digits = []
    while value:
        value, digit = divmod(value, base)
        digits.append(DIGITS[digit])
    return "".join(reversed(digits)) or "0"


def calculate(operation, left, right, bits):
    left, right = signed(left, bits), signed(right, bits)
    if operation in OPERATIONS:
        return OPERATIONS[operation](left, right) & mask(bits)
    if operation in ("LSH", "RSH"):
        if right < 0:
            raise ValueError("移位位数必须为非负整数")
        # Clamping larger counts gives the same fixed-width result and avoids huge shifts.
        count = min(right, bits)
        result = left << count if operation == "LSH" else left >> count
        return result & mask(bits)
    if operation not in ("÷", "MOD"):
        raise ValueError("未知运算")
    if not right:
        raise ValueError("除数不能为零")
    quotient = abs(left) // abs(right)
    if (left < 0) != (right < 0):
        quotient = -quotient
    return (quotient if operation == "÷" else left - quotient * right) & mask(bits)


class ProgrammerCalculator:
    def __init__(self):
        self.mode = "DEC"
        self.bits = WIDTHS["DWORD"]
        self.clear()

    def clear(self):
        self.pending = None
        self.enter(0)

    def enter(self, value, digits=None):
        self.value = value & mask(self.bits)
        self.digits = digits
        self.awaiting_operand = False

    def input_digit(self, digit):
        if digit not in DIGITS[:BASES[self.mode]]:
            return
        digits = (self.digits or "") + digit
        self.enter(parse_value(digits, self.mode), digits)

    def backspace(self):
        if self.awaiting_operand:
            return
        digits = (self.digits or self.format(self.mode))[:-1]
        value = parse_value(digits, self.mode) if digits not in ("", "-") else 0
        self.enter(value, digits)

    def set_mode(self, mode):
        self.mode = mode
        self.digits = None

    def set_width(self, bits):
        current = signed(self.value, self.bits)
        if self.pending is not None:
            left, operation = self.pending
            self.pending = (signed(left, self.bits) & mask(bits), operation)
        self.bits = bits
        self.value = current & mask(bits)
        self.digits = None

    def choose_operator(self, operation):
        self.equals()
        self.pending = (self.value, operation)
        self.awaiting_operand = True
        self.digits = None

    def equals(self):
        if self.pending is not None and not self.awaiting_operand:
            left, operation = self.pending
            self.enter(calculate(operation, left, self.value, self.bits))
            self.pending = None

    def negate(self):
        if self.digits == "-":
            self.enter(0)
        elif self.value == 0:
            self.enter(0, "-")
        else:
            self.enter(-signed(self.value, self.bits))

    def flip_bit(self, bit):
        self.enter(self.value ^ (1 << bit))

    def format(self, mode):
        return format_value(self.value, mode, self.bits)
