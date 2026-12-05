#!/usr/bin/env python3
"""
run_tests.py - rvasm 자동 검증

  python3 tests/run_tests.py

1) 과제 PDF 에 나온 인코딩 값과 비교 (sw, beq, li 0x12345FFF, la, 19쪽 리스팅 전체)
2) 오류 소스(tests/errors/*.s)가 모두 오류로 끝나고 .bin 을 만들지 않는지 확인
3) llvm-mc 가 있으면 예제 4개 + all_insns.s 를 LLVM 결과와 바이트 비교
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import rvasm  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


def assemble_text(src):
    """소스 문자열을 어셈블해서 (Assembler, 이미지) 반환"""
    with tempfile.NamedTemporaryFile("w", suffix=".s", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        asm = rvasm.Assembler()
        out = asm.assemble(path)
        img = rvasm.build_image(asm, out) if out is not None and not asm.errors else None
        return asm, img
    finally:
        os.unlink(path)


def words(img):
    return [int.from_bytes(img[i:i + 4], "little") for i in range(0, len(img), 4)]


print("1) 과제 PDF 의 기대값과 비교")
_, img = assemble_text(".text\n sw t0, 8(sp)\n")
check("sw t0, 8(sp) = 0x00512423 (8쪽)", words(img) == [0x00512423], f"{words(img)}")

_, img = assemble_text(".text\n beq a0, a1, L\n nop\nL: nop\n")
check("beq a0, a1, +8 = 0x00B50463 (8쪽)", words(img)[0] == 0x00B50463, hex(words(img)[0]))

_, img = assemble_text(".text\n li t0, 0x12345FFF\n")
check("li t0, 0x12345FFF -> lui 0x12346 / addi -1 (12쪽)",
      words(img) == [0x123462B7, 0xFFF28293], [hex(w) for w in words(img)])

_, img = assemble_text(".text\n li t0, 0x1000\n")
check("li t0, 0x1000 -> lo==0 이어도 lui+addi 2명령 (12쪽)", len(words(img)) == 2)

_, img = assemble_text(".text\n li t0, -5\n")
check("li t0, -5 -> addi 1명령", words(img) == [0xFFB00293])

_, img = assemble_text(".text\n nop\n nop\n la t0, X\n .space 0x3F0\nX: nop\n")
check("la: PC=0x10008, symbol=0x10400 -> auipc 0 / addi 0x3F8 (12쪽)",
      words(img)[2:4] == [0x00000297, 0x3F828293], [hex(w) for w in words(img)[2:4]])

_, img = assemble_text(".text\n mret\n wfi\n ecall\n ebreak\n fence\n nop\n")
check("고정 인코딩 mret/wfi/ecall/ebreak/fence/nop",
      words(img) == [0x30200073, 0x10500073, 0x73, 0x00100073, 0x0FF0000F, 0x13])

asm, img = assemble_text(open(os.path.join(HERE, "pdf_listing.s"), encoding="utf-8").read())
expect = [0x00040137, 0x00010113, 0xFF2002B7, 0x00028293, 0x00000317, 0x02030313,
          0x00032383, 0x00138393, 0x00732023, 0x0072A023, 0xFF1FF06F, 0x00000000, 0x00000000]
check("19쪽 리스팅 13워드 전부 일치", words(img) == expect,
      "\n      got " + " ".join(f"{w:08X}" for w in words(img)))
check("19쪽: count 주소 = 0x00010030", asm.addr.get("count") == 0x10030)
check(".bss 는 파일에 포함되지 않음", len(img) == 0x34)
check("_bss_start/_bss_end 계산", asm.predefined()["_bss_start"] == 0x10040
      and asm.predefined()["_bss_end"] == 0x100C0)

asm, img = assemble_text(open(os.path.join(HERE, "pdf_example21.s"), encoding="utf-8").read())
check("21쪽 예제: 오류 없이 어셈블, show 전방 참조, count 는 data 첫 주소",
      img is not None and asm.addr["count"] == asm.base["data"] and asm.addr["show"] > asm.addr["main"])

_, img = assemble_text(".data\nname: .asciz \"rtos\"\nf: .half 100, 250\n.text\n nop\n")
check(".asciz \"rtos\" -> 72 74 6F 73 00, .half 리틀엔디안",
      img[16:16 + 9] == bytes([0x72, 0x74, 0x6F, 0x73, 0x00, 0x64, 0x00, 0xFA, 0x00]))

_, img = assemble_text(".data\n.byte 1\n.align 2\n.word 42\n.text\n nop\n")
check(".align 2 -> 0 패딩 후 4바이트 경계", img[16:24] == bytes([1, 0, 0, 0, 42, 0, 0, 0]))

print("\n2) 오류 처리 (오류가 나야 하고 .bin 이 생기면 안 됨)")
tmpdir = tempfile.mkdtemp()
for path in sorted(glob.glob(os.path.join(HERE, "errors", "*.s"))):
    out_bin = os.path.join(tmpdir, os.path.basename(path)[:-2] + ".bin")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "rvasm.py"), path, "-o", out_bin],
                       capture_output=True, text=True)
    first = r.stderr.strip().splitlines()[0] if r.stderr.strip() else ""
    check(f"{os.path.basename(path):24} -> {first.split('오류: ')[-1]}",
          r.returncode == 1 and not os.path.exists(out_bin))
shutil.rmtree(tmpdir)

print("\n3) LLVM(llvm-mc + ld.lld) 과 바이트 단위 비교")
if shutil.which("llvm-mc") and shutil.which("ld.lld"):
    files = sorted(glob.glob(os.path.join(ROOT, "examples", "*.s"))) + \
        [os.path.join(HERE, "all_insns.s")]
    r = subprocess.run([sys.executable, os.path.join(HERE, "compare_llvm.py")] + files,
                       capture_output=True, text=True)
    for line in r.stdout.strip().splitlines():
        if line.startswith("   "):
            print("      " + line.strip())
        else:
            check(line, "-> 일치" in line)
else:
    print("  (llvm-mc / ld.lld 가 없어서 건너뜀)")

print(f"\n결과: {passed} 통과, {failed} 실패")
sys.exit(1 if failed else 0)
