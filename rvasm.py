#!/usr/bin/env python3
"""
rvasm.py - 최소 기능 RV32IM (+ Zicsr) 어셈블러

  사용법:  python3 rvasm.py prog.s            -> prog.bin, prog.lst 생성
           python3 rvasm.py prog.s -o out.bin  -> 출력 파일 이름 지정
           python3 rvasm.py prog.s --no-lst    -> .lst 생략

  - 2-pass 구조 (Pass 1: 주소 배정, Pass 2: 인코딩)
  - .text 는 0x00010000 에서 시작, .data 는 text 끝을 16바이트로 올린 곳,
    .bss 는 data 끝을 16바이트로 올린 곳 (파일에는 기록하지 않음)
  - 출력: raw binary (text || 0 패딩 || data), 리스팅(.lst)
  - 오류가 하나라도 있으면 .bin 을 만들지 않는다
"""

import os
import sys

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------
TEXT_START = 0x00010000
STACK_TOP = 0x00040000

REGISTERS = {f"x{i}": i for i in range(32)}
REGISTERS.update({
    "zero": 0, "ra": 1, "sp": 2, "gp": 3, "tp": 4,
    "t0": 5, "t1": 6, "t2": 7,
    "s0": 8, "fp": 8, "s1": 9,
    "a0": 10, "a1": 11, "a2": 12, "a3": 13, "a4": 14, "a5": 15, "a6": 16, "a7": 17,
    "s2": 18, "s3": 19, "s4": 20, "s5": 21, "s6": 22, "s7": 23,
    "s8": 24, "s9": 25, "s10": 26, "s11": 27,
    "t3": 28, "t4": 29, "t5": 30, "t6": 31,
})

CSR_NAMES = {
    "mstatus": 0x300, "mie": 0x304, "mtvec": 0x305, "mscratch": 0x340,
    "mepc": 0x341, "mcause": 0x342, "mtval": 0x343, "mip": 0x344,
    "mhartid": 0xF14,
}

# R-type: 이름 -> (funct7, funct3)      opcode 0110011
R_TYPE = {
    "add": (0b0000000, 0b000), "sub": (0b0100000, 0b000),
    "sll": (0b0000000, 0b001), "slt": (0b0000000, 0b010),
    "sltu": (0b0000000, 0b011), "xor": (0b0000000, 0b100),
    "srl": (0b0000000, 0b101), "sra": (0b0100000, 0b101),
    "or": (0b0000000, 0b110), "and": (0b0000000, 0b111),
    # M 확장
    "mul": (0b0000001, 0b000), "mulh": (0b0000001, 0b001),
    "mulhsu": (0b0000001, 0b010), "mulhu": (0b0000001, 0b011),
    "div": (0b0000001, 0b100), "divu": (0b0000001, 0b101),
    "rem": (0b0000001, 0b110), "remu": (0b0000001, 0b111),
}
# I-type 산술: 이름 -> funct3            opcode 0010011
I_ARITH = {"addi": 0b000, "slti": 0b010, "sltiu": 0b011,
           "xori": 0b100, "ori": 0b110, "andi": 0b111}
# 시프트 즉시값: 이름 -> (funct7, funct3)
I_SHIFT = {"slli": (0b0000000, 0b001), "srli": (0b0000000, 0b101),
           "srai": (0b0100000, 0b101)}
# 로드: 이름 -> funct3                   opcode 0000011
LOADS = {"lb": 0b000, "lh": 0b001, "lw": 0b010, "lbu": 0b100, "lhu": 0b101}
# 스토어: 이름 -> funct3                 opcode 0100011
STORES = {"sb": 0b000, "sh": 0b001, "sw": 0b010}
# 분기: 이름 -> funct3                   opcode 1100011
BRANCHES = {"beq": 0b000, "bne": 0b001, "blt": 0b100,
            "bge": 0b101, "bltu": 0b110, "bgeu": 0b111}
# CSR: 이름 -> funct3                    opcode 1110011
CSR_REG = {"csrrw": 0b001, "csrrs": 0b010, "csrrc": 0b011}
CSR_IMM = {"csrrwi": 0b101, "csrrsi": 0b110, "csrrci": 0b111}
# 고정 인코딩
FIXED = {"ecall": 0x00000073, "ebreak": 0x00100073, "fence": 0x0FF0000F,
         "mret": 0x30200073, "wfi": 0x10500073}

OP_R, OP_IMM, OP_LOAD, OP_STORE = 0b0110011, 0b0010011, 0b0000011, 0b0100011
OP_BRANCH, OP_JAL, OP_JALR = 0b1100011, 0b1101111, 0b1100111
OP_LUI, OP_AUIPC, OP_SYSTEM = 0b0110111, 0b0010111, 0b1110011

PSEUDOS = {"li", "la", "mv", "nop", "not", "neg", "j", "jr", "call", "ret",
           "beqz", "bnez", "bltz", "bgez", "blez", "bgtz",
           "bgt", "ble", "bgtu", "bleu", "seqz", "snez", "sltz", "sgtz",
           "csrr", "csrw", "csrs", "csrc", "csrwi", "csrsi", "csrci"}

REAL_INSNS = (set(R_TYPE) | set(I_ARITH) | set(I_SHIFT) | set(LOADS) | set(STORES)
              | set(BRANCHES) | set(CSR_REG) | set(CSR_IMM) | set(FIXED)
              | {"lui", "auipc", "jal", "jalr"})

DIRECTIVES = {".text", ".data", ".bss", ".globl", ".global", ".equ",
              ".byte", ".half", ".word", ".ascii", ".asciz", ".space", ".align"}


class AsmError(Exception):
    pass


# ---------------------------------------------------------------------------
# 문자/문자열 리터럴
# ---------------------------------------------------------------------------
ESCAPES = {"n": 10, "t": 9, "r": 13, "0": 0, "\\": 92, '"': 34, "'": 39,
           "b": 8, "a": 7, "f": 12, "v": 11}


def read_escape(s, i):
    """s[i] 는 '\\' 다음 글자. (값, 다음 인덱스) 반환"""
    c = s[i]
    if c == "x":
        j = i + 1
        while j < len(s) and j < i + 3 and s[j] in "0123456789abcdefABCDEF":
            j += 1
        if j == i + 1:
            raise AsmError("잘못된 \\x 이스케이프")
        return int(s[i + 1:j], 16), j
    if c in ESCAPES:
        return ESCAPES[c], i + 1
    raise AsmError(f"알 수 없는 이스케이프 '\\{c}'")


def parse_string(tok):
    """'"..."' 형태의 문자열 하나를 bytes 로"""
    tok = tok.strip()
    if len(tok) < 2 or tok[0] != '"' or tok[-1] != '"':
        raise AsmError(f"문자열이 아님: {tok}")
    body, out, i = tok[1:-1], bytearray(), 0
    while i < len(body):
        c = body[i]
        if c == "\\":
            v, i = read_escape(body, i + 1)
            out.append(v)
        else:
            out += c.encode("utf-8")
            i += 1
    return bytes(out)


# ---------------------------------------------------------------------------
# 수식 계산기  (+ - * / % << >> & | ^ ~ 괄호, 숫자, 문자 상수, 심볼)
# ---------------------------------------------------------------------------
def tokenize_expr(s):
    toks, i = [], 0
    while i < len(s):
        c = s[i]
        if c.isspace():
            i += 1
        elif c.isdigit():
            j = i
            while j < len(s) and (s[j].isalnum() or s[j] == "_"):
                j += 1
            text = s[i:j].lower().replace("_", "")
            try:
                if text.startswith("0x"):
                    v = int(text[2:], 16)
                elif text.startswith("0b"):
                    v = int(text[2:], 2)
                else:
                    v = int(text, 10)
            except ValueError:
                raise AsmError(f"잘못된 숫자 '{s[i:j]}'")
            toks.append(("num", v))
            i = j
        elif c == "'":
            if i + 1 >= len(s):
                raise AsmError("문자 상수가 닫히지 않음")
            if s[i + 1] == "\\":
                v, j = read_escape(s, i + 2)
            else:
                v, j = ord(s[i + 1]), i + 2
            if j >= len(s) or s[j] != "'":
                raise AsmError("문자 상수가 닫히지 않음")
            toks.append(("num", v))
            i = j + 1
        elif c.isalpha() or c in "_.":
            j = i
            while j < len(s) and (s[j].isalnum() or s[j] in "_."):
                j += 1
            toks.append(("sym", s[i:j]))
            i = j
        elif s.startswith("<<", i) or s.startswith(">>", i):
            toks.append(("op", s[i:i + 2]))
            i += 2
        elif c in "+-*/%&|^~()":
            toks.append(("op", c))
            i += 1
        else:
            raise AsmError(f"수식에 쓸 수 없는 문자 '{c}'")
    return toks


def eval_expr(text, lookup):
    """text 를 정수로 계산. lookup(name) 은 심볼 값을 돌려주거나 AsmError."""
    toks = tokenize_expr(text)
    if not toks:
        raise AsmError("값이 비어 있음")
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else (None, None)

    def take():
        t = peek()
        pos[0] += 1
        return t

    levels = [["|"], ["^"], ["&"], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]]

    def binary(level):
        if level == len(levels):
            return unary()
        left = binary(level + 1)
        while peek()[0] == "op" and peek()[1] in levels[level]:
            op = take()[1]
            right = binary(level + 1)
            if op == "|": left |= right
            elif op == "^": left ^= right
            elif op == "&": left &= right
            elif op == "<<": left <<= right
            elif op == ">>": left >>= right
            elif op == "+": left += right
            elif op == "-": left -= right
            elif op == "*": left *= right
            else:
                if right == 0:
                    raise AsmError("0 으로 나눔")
                q = abs(left) // abs(right)
                if (left < 0) != (right < 0):
                    q = -q
                left = q if op == "/" else left - q * right
        return left

    def unary():
        kind, v = peek()
        if kind == "op" and v in "-+~":
            take()
            x = unary()
            return -x if v == "-" else (~x if v == "~" else x)
        if kind == "op" and v == "(":
            take()
            x = binary(0)
            if take() != ("op", ")"):
                raise AsmError("괄호가 맞지 않음")
            return x
        if kind == "num":
            take()
            return v
        if kind == "sym":
            take()
            return lookup(v)
        raise AsmError(f"수식 오류: '{text}'")

    result = binary(0)
    if pos[0] != len(toks):
        raise AsmError(f"수식 오류: '{text}'")
    return result


# ---------------------------------------------------------------------------
# 소스 줄 나누기
# ---------------------------------------------------------------------------
def strip_comment(line):
    """따옴표 안의 # 은 무시하고 주석을 제거"""
    in_str = in_chr = False
    i = 0
    while i < len(line):
        c = line[i]
        if c == "\\" and (in_str or in_chr):
            i += 2
            continue
        if c == '"' and not in_chr:
            in_str = not in_str
        elif c == "'" and not in_str:
            in_chr = not in_chr
        elif c == "#" and not in_str and not in_chr:
            return line[:i]
        i += 1
    return line


def split_operands(s):
    """쉼표로 나누되 문자열/문자 상수/괄호 안의 쉼표는 무시"""
    ops, cur, depth = [], "", 0
    in_str = in_chr = False
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and (in_str or in_chr):
            cur += s[i:i + 2]
            i += 2
            continue
        if c == '"' and not in_chr:
            in_str = not in_str
        elif c == "'" and not in_str:
            in_chr = not in_chr
        elif not in_str and not in_chr:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == "," and depth == 0:
                ops.append(cur.strip())
                cur = ""
                i += 1
                continue
        cur += c
        i += 1
    if cur.strip():
        ops.append(cur.strip())
    elif ops:
        raise AsmError("피연산자가 비어 있음")
    return ops


def is_ident(s):
    return bool(s) and (s[0].isalpha() or s[0] in "_.") and \
        all(ch.isalnum() or ch in "_." for ch in s)


def parse_line(line):
    """(라벨 목록, 니모닉 또는 None, 피연산자 문자열)"""
    text = strip_comment(line).strip()
    labels = []
    while True:
        k = text.find(":")
        if k <= 0 or not is_ident(text[:k].strip()) or " " in text[:k].strip():
            break
        labels.append(text[:k].strip())
        text = text[k + 1:].strip()
    if not text:
        return labels, None, ""
    parts = text.split(None, 1)
    return labels, parts[0], (parts[1] if len(parts) > 1 else "")


# ---------------------------------------------------------------------------
# 인코딩 도우미
# ---------------------------------------------------------------------------
def check_range(v, lo, hi, what):
    if not lo <= v <= hi:
        raise AsmError(f"{what} 범위 초과: {v} (허용 {lo} ~ {hi})")
    return v


def enc_r(f7, rs2, rs1, f3, rd, op):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def enc_i(imm, rs1, f3, rd, op):
    check_range(imm, -2048, 2047, "12비트 즉시값")
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def enc_s(imm, rs2, rs1, f3, op):
    check_range(imm, -2048, 2047, "12비트 오프셋")
    imm &= 0xFFF
    return ((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((imm & 0x1F) << 7) | op


def enc_b(off, rs2, rs1, f3, op):
    check_range(off, -4096, 4094, "분기 거리")
    if off & 1:
        raise AsmError(f"분기 오프셋이 홀수: {off}")
    o = off & 0x1FFF
    return (((o >> 12) & 1) << 31) | (((o >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15) \
        | (f3 << 12) | (((o >> 1) & 0xF) << 8) | (((o >> 11) & 1) << 7) | op


def enc_u(imm20, rd, op):
    check_range(imm20, -(1 << 19), (1 << 20) - 1, "20비트 즉시값")
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | op


def enc_j(off, rd, op):
    check_range(off, -(1 << 20), (1 << 20) - 2, "점프 거리")
    if off & 1:
        raise AsmError(f"점프 오프셋이 홀수: {off}")
    o = off & 0x1FFFFF
    return (((o >> 20) & 1) << 31) | (((o >> 1) & 0x3FF) << 21) | (((o >> 11) & 1) << 20) \
        | (((o >> 12) & 0xFF) << 12) | (rd << 7) | op


def to_signed32(v):
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def hi_lo(v):
    """32비트 값 v 를 lui/auipc 용 hi20 과 addi 용 lo12 로 나눈다 (0x800 보정)"""
    v = to_signed32(v)
    hi = (v + 0x800) >> 12          # 파이썬 >> 는 산술 시프트
    lo = v - (hi << 12)             # -2048 ~ 2047
    return hi & 0xFFFFF, lo


# ---------------------------------------------------------------------------
# 어셈블러
# ---------------------------------------------------------------------------
class Statement:
    def __init__(self, lineno, src, section, offset, mnem, ops, size):
        self.lineno, self.src = lineno, src
        self.section, self.offset = section, offset
        self.mnem, self.ops, self.size = mnem, ops, size
        self.labels = []


class Assembler:
    def __init__(self):
        self.errors, self.warnings = [], []
        self.equs = {}            # 이름 -> 값
        self.labels = {}          # 이름 -> (영역, 오프셋)
        self.label_line = {}
        self.globals = set()
        self.stmts = []
        self.addr = {}            # 최종 심볼 주소 (Pass 1 끝에 계산)
        self.base = {}
        self.sizes = {}

    # ---- 오류 ----------------------------------------------------------
    def error(self, lineno, src, msg):
        self.errors.append(f"{self.fname}:{lineno}: 오류: {msg}\n    {src.strip()}")

    def warn(self, lineno, src, msg):
        self.warnings.append(f"{self.fname}:{lineno}: 경고: {msg}\n    {src.strip()}")

    # ---- 심볼 ----------------------------------------------------------
    def predefined(self):
        return {"TEXT_START": TEXT_START, "_stack_top": STACK_TOP,
                "_data_start": self.base.get("data"),
                "_bss_start": self.base.get("bss"),
                "_bss_end": (self.base["bss"] + self.sizes["bss"]) if "bss" in self.base else None}

    def lookup_const(self, name):
        """Pass 1 용: .equ 와 이미 값이 정해진 상수만"""
        if name in self.equs:
            return self.equs[name]
        if name in ("TEXT_START", "_stack_top"):
            return self.predefined()[name]
        raise AsmError(f"정의되지 않은 심볼 '{name}'")

    def lookup_all(self, name):
        """Pass 2 용: 라벨 주소까지"""
        if name in self.equs:
            return self.equs[name]
        if name in self.addr:
            return self.addr[name]
        pre = self.predefined()
        if name in pre and pre[name] is not None:
            return pre[name]
        raise AsmError(f"정의되지 않은 라벨/심볼 '{name}'")

    def value(self, text):
        return eval_expr(text, self.lookup_all)

    # ---- 피연산자 해석 --------------------------------------------------
    @staticmethod
    def reg(tok):
        r = REGISTERS.get(tok.strip().lower())
        if r is None:
            raise AsmError(f"잘못된 레지스터 '{tok}'")
        return r

    def mem(self, tok):
        """imm(rs1) -> (imm, rs1).  imm 생략 시 0"""
        tok = tok.strip()
        if not tok.endswith(")") or "(" not in tok:
            raise AsmError(f"메모리 피연산자는 imm(rs1) 형식이어야 함: '{tok}'")
        k = tok.rfind("(")
        imm_txt, reg_txt = tok[:k].strip(), tok[k + 1:-1]
        imm = self.value(imm_txt) if imm_txt else 0
        return imm, self.reg(reg_txt)

    def csr(self, tok):
        t = tok.strip()
        if t.lower() in CSR_NAMES:
            return CSR_NAMES[t.lower()]
        return check_range(self.value(t), 0, 0xFFF, "CSR 번호")

    @staticmethod
    def nops(ops, n, mnem):
        if len(ops) != n:
            raise AsmError(f"'{mnem}' 는 피연산자 {n}개가 필요함 (받은 개수 {len(ops)})")

    # ---- Pass 1 --------------------------------------------------------
    def insn_size(self, mnem, ops):
        if mnem == "la":
            return 8
        if mnem == "li":
            if len(ops) != 2:
                return 4  # 오류는 Pass 2 에서
            try:
                v = to_signed32(eval_expr(ops[1], self.lookup_const))
            except AsmError:
                return 8  # 라벨 등 아직 모르는 값 -> 항상 2명령
            return 4 if -2048 <= v <= 2047 else 8
        return 4

    def pass1(self, lines):
        section = "text"
        pc = {"text": 0, "data": 0, "bss": 0}
        pending = []
        for lineno, src in enumerate(lines, 1):
            try:
                labels, mnem, rest = parse_line(src)
                for lab in labels:
                    if lab in self.labels or lab in self.equs or lab in self.predefined():
                        raise AsmError(f"중복 정의된 라벨 '{lab}' "
                                       f"(처음 정의: {self.label_line.get(lab, '?')}번째 줄)")
                    self.labels[lab] = (section, pc[section])
                    self.label_line[lab] = lineno
                    pending.append(lab)
                if mnem is None:
                    continue
                m = mnem.lower()
                ops = split_operands(rest) if rest.strip() else []
                size = 0
                if m.startswith("."):
                    if m not in DIRECTIVES:
                        raise AsmError(f"지원하지 않는 지시어 '{mnem}'")
                    if m in (".text", ".data", ".bss"):
                        if ops:
                            raise AsmError(f"'{m}' 는 피연산자를 받지 않음")
                        section = m[1:]
                        continue
                    if m in (".globl", ".global"):
                        for o in ops:
                            if not is_ident(o):
                                raise AsmError(f"잘못된 심볼 이름 '{o}'")
                            self.globals.add(o)
                        continue
                    if m == ".equ":
                        self.nops(ops, 2, m)
                        name = ops[0]
                        if not is_ident(name):
                            raise AsmError(f"잘못된 이름 '{name}'")
                        if name in self.equs or name in self.labels or name in self.predefined():
                            raise AsmError(f"'{name}' 은 이미 정의됨 (.equ 재정의 불가)")
                        self.equs[name] = eval_expr(ops[1], self.lookup_const)
                        continue
                    if section == "bss" and m not in (".space", ".align"):
                        raise AsmError(f".bss 에는 '{m}' 를 쓸 수 없음 (.space/.align 만 허용)")
                    size = self.data_size(m, ops, pc[section], lineno, src)
                else:
                    if m not in REAL_INSNS and m not in PSEUDOS:
                        raise AsmError(f"알 수 없는 명령 '{mnem}'")
                    if section != "text":
                        raise AsmError(f"명령은 .text 에만 둘 수 있음 (현재 .{section})")
                    if pc["text"] % 4:
                        self.warn(lineno, src, "명령 주소가 4의 배수가 아님 (.align 2 필요)")
                    size = self.insn_size(m, ops)
                st = Statement(lineno, src, section, pc[section], m, ops, size)
                st.labels = pending
                pending = []
                self.stmts.append(st)
                pc[section] += size
            except AsmError as e:
                self.error(lineno, src, str(e))

        # 영역 배치 (16바이트 정렬)
        self.sizes = dict(pc)
        self.base["text"] = TEXT_START
        self.base["data"] = align_up(TEXT_START + pc["text"], 16)
        self.base["bss"] = align_up(self.base["data"] + pc["data"], 16)
        for name, (sec, off) in self.labels.items():
            self.addr[name] = self.base[sec] + off

    def data_size(self, m, ops, pc, lineno, src):
        if m == ".byte":
            return len(ops)
        if m == ".half":
            if pc % 2:
                self.warn(lineno, src, ".half 가 2의 배수 주소에 있지 않음")
            return 2 * len(ops)
        if m == ".word":
            if pc % 4:
                self.warn(lineno, src, ".word 가 4의 배수 주소에 있지 않음")
            return 4 * len(ops)
        if m in (".ascii", ".asciz"):
            if not ops:
                raise AsmError(f"'{m}' 에 문자열이 없음")
            return sum(len(parse_string(o)) + (1 if m == ".asciz" else 0) for o in ops)
        if m == ".space":
            self.nops(ops, 1, m)
            n = eval_expr(ops[0], self.lookup_const)
            return check_range(n, 0, 1 << 24, ".space 크기")
        if m == ".align":
            self.nops(ops, 1, m)
            k = check_range(eval_expr(ops[0], self.lookup_const), 0, 4, ".align 값")
            a = 1 << k
            return (a - pc % a) % a
        raise AsmError(f"지원하지 않는 지시어 '{m}'")

    # ---- Pass 2 --------------------------------------------------------
    def pass2(self):
        out = {"text": bytearray(), "data": bytearray()}
        self.listing = []         # (주소, [32비트 워드 또는 bytes], 소스, 확장 설명)
        for st in self.stmts:
            pc = self.base[st.section] + st.offset
            try:
                if st.mnem.startswith("."):
                    data = self.encode_data(st)
                    if st.section != "bss":
                        out[st.section] += data
                    self.listing.append((pc, data, st, "data"))
                else:
                    words = self.encode_insn(st.mnem, st.ops, pc)
                    if len(words) * 4 != st.size:
                        raise AsmError("내부 오류: Pass 1/2 크기 불일치")
                    for w in words:
                        out["text"] += w.to_bytes(4, "little")
                    self.listing.append((pc, words, st, "insn"))
            except AsmError as e:
                self.error(st.lineno, st.src, str(e))
                # 주소가 어긋나지 않도록 자리를 채워 둔다
                if st.section != "bss":
                    out[st.section] += bytes(st.size)
        return out

    def encode_data(self, st):
        m, ops = st.mnem, st.ops
        if m in (".byte", ".half", ".word"):
            n, lo = {".byte": (1, -128), ".half": (2, -32768), ".word": (4, -(1 << 31))}[m]
            hi = (1 << (8 * n)) - 1
            buf = bytearray()
            for o in ops:
                v = check_range(self.value(o), lo, hi, f"{m} 값")
                buf += (v & hi).to_bytes(n, "little")
            return bytes(buf)
        if m in (".ascii", ".asciz"):
            buf = bytearray()
            for o in ops:
                buf += parse_string(o) + (b"\0" if m == ".asciz" else b"")
            return bytes(buf)
        # .space / .align : 크기는 Pass 1 에서 결정
        return bytes(st.size)

    def encode_insn(self, m, ops, pc):
        """명령 하나를 32비트 정수 리스트로 (가상 명령은 여러 개일 수 있음)"""
        R, V = self.reg, self.value
        # ---------- 가상 명령 -------------------------------------------
        if m == "li":
            self.nops(ops, 2, m)
            rd, v = R(ops[0]), V(ops[1])
            check_range(v, -(1 << 31), (1 << 32) - 1, "li 값")
            v = to_signed32(v)
            if -2048 <= v <= 2047 and self._li_short(ops):
                return [enc_i(v, 0, 0b000, rd, OP_IMM)]
            hi, lo = hi_lo(v)
            return [enc_u(hi, rd, OP_LUI), enc_i(lo, rd, 0b000, rd, OP_IMM)]
        if m == "la":
            self.nops(ops, 2, m)
            rd = R(ops[0])
            hi, lo = hi_lo(V(ops[1]) - pc)
            return [enc_u(hi, rd, OP_AUIPC), enc_i(lo, rd, 0b000, rd, OP_IMM)]
        if m == "nop":
            self.nops(ops, 0, m)
            return [enc_i(0, 0, 0, 0, OP_IMM)]
        if m == "mv":
            self.nops(ops, 2, m)
            return [enc_i(0, R(ops[1]), 0, R(ops[0]), OP_IMM)]
        if m == "not":
            self.nops(ops, 2, m)
            return [enc_i(-1, R(ops[1]), 0b100, R(ops[0]), OP_IMM)]
        if m == "neg":
            self.nops(ops, 2, m)
            return [enc_r(0b0100000, R(ops[1]), 0, 0b000, R(ops[0]), OP_R)]
        if m == "seqz":
            self.nops(ops, 2, m)
            return [enc_i(1, R(ops[1]), 0b011, R(ops[0]), OP_IMM)]
        if m == "snez":
            self.nops(ops, 2, m)
            return [enc_r(0, R(ops[1]), 0, 0b011, R(ops[0]), OP_R)]
        if m == "sltz":
            self.nops(ops, 2, m)
            return [enc_r(0, 0, R(ops[1]), 0b010, R(ops[0]), OP_R)]
        if m == "sgtz":
            self.nops(ops, 2, m)
            return [enc_r(0, R(ops[1]), 0, 0b010, R(ops[0]), OP_R)]
        if m == "j":
            self.nops(ops, 1, m)
            return [enc_j(V(ops[0]) - pc, 0, OP_JAL)]
        if m == "call":
            self.nops(ops, 1, m)
            return [enc_j(V(ops[0]) - pc, 1, OP_JAL)]
        if m == "jr":
            self.nops(ops, 1, m)
            return [enc_i(0, R(ops[0]), 0, 0, OP_JALR)]
        if m == "ret":
            self.nops(ops, 0, m)
            return [enc_i(0, 1, 0, 0, OP_JALR)]
        if m in ("beqz", "bnez", "bltz", "bgez", "blez", "bgtz"):
            self.nops(ops, 2, m)
            rs, off = R(ops[0]), V(ops[1]) - pc
            a, b, name = {"beqz": (rs, 0, "beq"), "bnez": (rs, 0, "bne"),
                          "bltz": (rs, 0, "blt"), "bgez": (rs, 0, "bge"),
                          "blez": (0, rs, "bge"), "bgtz": (0, rs, "blt")}[m]
            return [enc_b(off, b, a, BRANCHES[name], OP_BRANCH)]
        if m in ("bgt", "ble", "bgtu", "bleu"):
            self.nops(ops, 3, m)
            name = {"bgt": "blt", "ble": "bge", "bgtu": "bltu", "bleu": "bgeu"}[m]
            # 피연산자 순서를 바꾼다: bgt a, b, L == blt b, a, L
            return [enc_b(V(ops[2]) - pc, R(ops[0]), R(ops[1]), BRANCHES[name], OP_BRANCH)]
        if m == "csrr":
            self.nops(ops, 2, m)
            return [enc_i_csr(self.csr(ops[1]), 0, CSR_REG["csrrs"], R(ops[0]))]
        if m in ("csrw", "csrs", "csrc"):
            self.nops(ops, 2, m)
            f3 = CSR_REG["csrr" + m[3]]
            return [enc_i_csr(self.csr(ops[0]), R(ops[1]), f3, 0)]
        if m in ("csrwi", "csrsi", "csrci"):
            self.nops(ops, 2, m)
            f3 = CSR_IMM["csrr" + m[3] + "i"]
            uimm = check_range(V(ops[1]), 0, 31, "CSR 5비트 상수")
            return [enc_i_csr(self.csr(ops[0]), uimm, f3, 0)]

        # ---------- 실제 명령 -------------------------------------------
        if m in R_TYPE:
            self.nops(ops, 3, m)
            f7, f3 = R_TYPE[m]
            return [enc_r(f7, R(ops[2]), R(ops[1]), f3, R(ops[0]), OP_R)]
        if m in I_ARITH:
            self.nops(ops, 3, m)
            return [enc_i(V(ops[2]), R(ops[1]), I_ARITH[m], R(ops[0]), OP_IMM)]
        if m in I_SHIFT:
            self.nops(ops, 3, m)
            f7, f3 = I_SHIFT[m]
            sh = check_range(V(ops[2]), 0, 31, "시프트 양(shamt)")
            return [(f7 << 25) | (sh << 20) | (R(ops[1]) << 15) | (f3 << 12) | (R(ops[0]) << 7) | OP_IMM]
        if m in LOADS:
            self.nops(ops, 2, m)
            imm, rs1 = self.mem(ops[1])
            return [enc_i(imm, rs1, LOADS[m], R(ops[0]), OP_LOAD)]
        if m in STORES:
            self.nops(ops, 2, m)
            imm, rs1 = self.mem(ops[1])
            return [enc_s(imm, R(ops[0]), rs1, STORES[m], OP_STORE)]
        if m in BRANCHES:
            self.nops(ops, 3, m)
            return [enc_b(V(ops[2]) - pc, R(ops[1]), R(ops[0]), BRANCHES[m], OP_BRANCH)]
        if m == "lui" or m == "auipc":
            self.nops(ops, 2, m)
            return [enc_u(V(ops[1]), R(ops[0]), OP_LUI if m == "lui" else OP_AUIPC)]
        if m == "jal":
            if len(ops) == 1:          # jal label  ==  jal ra, label
                return [enc_j(V(ops[0]) - pc, 1, OP_JAL)]
            self.nops(ops, 2, m)
            return [enc_j(V(ops[1]) - pc, R(ops[0]), OP_JAL)]
        if m == "jalr":
            if len(ops) == 1:          # jalr rs  ==  jalr ra, 0(rs)
                return [enc_i(0, R(ops[0]), 0, 1, OP_JALR)]
            if len(ops) == 2:          # jalr rd, imm(rs1)
                imm, rs1 = self.mem(ops[1])
                return [enc_i(imm, rs1, 0, R(ops[0]), OP_JALR)]
            self.nops(ops, 3, m)       # jalr rd, rs1, imm
            return [enc_i(V(ops[2]), R(ops[1]), 0, R(ops[0]), OP_JALR)]
        if m in CSR_REG:
            self.nops(ops, 3, m)
            return [enc_i_csr(self.csr(ops[1]), R(ops[2]), CSR_REG[m], R(ops[0]))]
        if m in CSR_IMM:
            self.nops(ops, 3, m)
            uimm = check_range(V(ops[2]), 0, 31, "CSR 5비트 상수")
            return [enc_i_csr(self.csr(ops[1]), uimm, CSR_IMM[m], R(ops[0]))]
        if m in FIXED:
            if m == "fence" and ops:
                raise AsmError("fence 는 인자 없이만 지원 (fence iorw, iorw 로 인코딩)")
            self.nops(ops, 0, m)
            return [FIXED[m]]
        raise AsmError(f"알 수 없는 명령 '{m}'")

    def _li_short(self, ops):
        # Pass 1 에서 4바이트로 정한 li 만 1명령으로 (크기 일관성 유지)
        try:
            v = to_signed32(eval_expr(ops[1], self.lookup_const))
            return -2048 <= v <= 2047
        except AsmError:
            return False

    # ---- 전체 실행 ------------------------------------------------------
    def assemble(self, path):
        self.fname = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.pass1(lines)
        out = self.pass2() if not self.errors else None
        for name in self.globals:
            if name not in self.addr and name not in self.equs:
                self.warnings.append(f"{self.fname}: 경고: .globl '{name}' 이 정의되지 않음")
        return out


def enc_i_csr(csr, rs1, f3, rd):
    return (csr << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | OP_SYSTEM


def align_up(x, a):
    return (x + a - 1) // a * a


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------
def build_image(asm, out):
    text = out["text"]
    data = out["data"]
    if not data:
        return bytes(text)
    pad = asm.base["data"] - TEXT_START - len(text)
    return bytes(text) + bytes(pad) + bytes(data)


def write_listing(asm, path):
    L = []
    L.append(f"; rvasm listing  ({asm.fname})")
    L.append(f"; .text {asm.base['text']:08X} ({asm.sizes['text']} B)   "
             f".data {asm.base['data']:08X} ({asm.sizes['data']} B)   "
             f".bss {asm.base['bss']:08X} ({asm.sizes['bss']} B)")
    L.append("")
    last_text_end = None
    for pc, payload, st, kind in asm.listing:
        src = st.src.rstrip()
        if kind == "insn":
            for i, w in enumerate(payload):
                L.append(f"{pc + 4 * i:08X} {w:08X}  {src if i == 0 else ''}".rstrip())
            last_text_end = pc + 4 * len(payload)
        else:
            if st.section == "data" and last_text_end is not None and last_text_end < asm.base["data"]:
                for a in range(last_text_end, asm.base["data"], 4):
                    L.append(f"{a:08X} 00000000  (패딩)")
                last_text_end = None
            if st.section == "bss":
                L.append(f"{pc:08X} {'(bss)':8}  {src}  ; {st.size} 바이트 예약")
                continue
            if not payload:
                L.append(f"{pc:08X} {'':8}  {src}".rstrip())
                continue
            for i in range(0, len(payload), 4):
                chunk = payload[i:i + 4]
                hexs = " ".join(f"{b:02X}" for b in chunk)
                L.append(f"{pc + i:08X} {hexs:11}  {src if i == 0 else ''}".rstrip())
    # 심볼 테이블
    L.append("")
    L.append("SYMBOLS")
    rows = []
    for name, (sec, _) in asm.labels.items():
        rows.append((asm.addr[name], name, {"text": "T", "data": "D", "bss": "B"}[sec]))
    for name, v in asm.equs.items():
        rows.append((v & 0xFFFFFFFF, name, "="))
    for name, v in asm.predefined().items():
        rows.append((v, name, "P"))
    for v, name, kind in sorted(rows, key=lambda r: (r[2] in "=P", r[0], r[1])):
        g = "G" if name in asm.globals else ""
        L.append(f"  {name:20} {v:08X} {kind} {g}".rstrip())
    L.append("")
    L.append("; T=text D=data B=bss ==.equ P=미리 정의된 심볼 G=.globl")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="최소 기능 RV32IM 어셈블러")
    ap.add_argument("source", help="어셈블리 소스 (.s)")
    ap.add_argument("-o", "--output", help="출력 .bin 경로 (기본: 소스이름.bin)")
    ap.add_argument("--no-lst", action="store_true", help=".lst 를 만들지 않음")
    args = ap.parse_args(argv)

    asm = Assembler()
    try:
        out = asm.assemble(args.source)
    except OSError as e:
        print(f"파일을 열 수 없음: {e}", file=sys.stderr)
        return 2
    for w in asm.warnings:
        print(w, file=sys.stderr)
    if asm.errors:
        for e in asm.errors:
            print(e, file=sys.stderr)
        print(f"\n오류 {len(asm.errors)}개 - .bin 을 만들지 않았습니다.", file=sys.stderr)
        return 1

    stem = os.path.splitext(args.source)[0]
    bin_path = args.output or stem + ".bin"
    image = build_image(asm, out)
    with open(bin_path, "wb") as f:
        f.write(image)
    if not args.no_lst:
        write_listing(asm, os.path.splitext(bin_path)[0] + ".lst")
    print(f"{bin_path}: {len(image)} 바이트  (text {asm.sizes['text']} B @ {asm.base['text']:08X}, "
          f"data {asm.sizes['data']} B @ {asm.base['data']:08X}, bss {asm.sizes['bss']} B)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
