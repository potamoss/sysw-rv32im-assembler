#!/usr/bin/env python3
"""
compare_llvm.py - rvasm 의 출력과 LLVM(llvm-mc + ld.lld)로 만든 기준 바이너리를 바이트 단위로 비교

  python3 tests/compare_llvm.py examples/asm_example1.s [...]

LLVM 은 가상 명령을 확장하는 방식이 과제 규칙과 조금 다르다.
  - li : 하위 12비트가 0 이면 lui 하나만 쓴다 (과제는 항상 lui+addi)
  - call : auipc+jalr 2명령 (과제는 jal ra 1명령)
그래서 비교 전에 소스를 LLVM 용으로 바꿔 같은 확장이 나오게 한다.
  li rd, X (2명령)  ->  lui rd, %hi(X) / addi rd, rd, %lo(X)
  call X           ->  jal ra, X
그 외 명령/지시어/라벨 계산은 모두 LLVM 이 독립적으로 한다.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import rvasm  # noqa: E402

LINKER_SCRIPT = """
SECTIONS {
  . = 0x10000;
  .text : { *(.text) }
  . = ALIGN(16);
  .data : { *(.data) }
  . = ALIGN(16);
  .bss : { *(.bss) }
}
"""


def to_llvm_source(path):
    asm = rvasm.Assembler()
    out = asm.assemble(path)
    if out is None:
        raise SystemExit("\n".join(asm.errors))
    lines = open(path, encoding="utf-8").read().splitlines()
    for st in asm.stmts:
        if st.mnem not in ("li", "call"):
            continue
        labels, _, _ = rvasm.parse_line(st.src)
        prefix = "".join(f"{lab}: " for lab in labels)
        if st.mnem == "li" and st.size == 8:
            rd, expr = st.ops
            new = f"{prefix}lui {rd}, %hi({expr})\n        addi {rd}, {rd}, %lo({expr})"
        elif st.mnem == "call":
            new = f"{prefix}jal ra, {st.ops[0]}"
        else:
            continue
        lines[st.lineno - 1] = new
    return "\n".join(lines) + "\n", rvasm.build_image(asm, out)


def llvm_image(src_text, tmp):
    s = os.path.join(tmp, "p.s")
    o = os.path.join(tmp, "p.o")
    e = os.path.join(tmp, "p.elf")
    b = os.path.join(tmp, "p.bin")
    ld = os.path.join(tmp, "link.ld")
    open(s, "w").write(src_text)
    open(ld, "w").write(LINKER_SCRIPT)
    subprocess.run(["llvm-mc", "-triple=riscv32", "-mattr=+m,+zicsr,-c,-relax",
                    "-filetype=obj", s, "-o", o], check=True)
    subprocess.run(["ld.lld", "-T", ld, "--no-relax", o, "-o", e], check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text",
                    "--only-section=.data", e, b], check=True)
    return open(b, "rb").read()


def main(paths):
    ok = True
    for p in paths:
        src, mine = to_llvm_source(p)
        with tempfile.TemporaryDirectory() as tmp:
            ref = llvm_image(src, tmp)
        n_words = (max(len(mine), len(ref)) + 3) // 4
        diffs = []
        for i in range(n_words):
            a, b = mine[4 * i:4 * i + 4], ref[4 * i:4 * i + 4]
            if a != b:
                diffs.append((0x10000 + 4 * i, a.hex(), b.hex()))
        status = "일치" if not diffs and len(mine) == len(ref) else "불일치"
        print(f"{os.path.basename(p)}: rvasm {len(mine)} B / LLVM {len(ref)} B -> {status}")
        for addr, a, b in diffs[:20]:
            print(f"   {addr:08X}  rvasm={a}  llvm={b}")
        ok &= status == "일치"
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
