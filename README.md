# RV32IM 어셈블러 (rvasm)

시스템 소프트웨어 과제 — **최소 기능 RV32IM(+Zicsr) 어셈블러**.
어셈블리 소스(`.s`)를 읽어 CPUlator `rv32-de10-lite` 의 `0x00010000` 에 그대로 로드해 실행할 수 있는 raw 바이너리(`.bin`)와 리스팅(`.lst`)을 만든다.

- 구현 언어: Python 3 (표준 라이브러리만 사용, 파일 하나 `rvasm.py`)
- 구조: 2-pass (Pass 1 주소 배정 → Pass 2 인코딩)
- AI 사용: **AI(Claude)를 주로 사용**해서 만들었다. 사용한 프롬프트와 과정은 [`docs/03_AI_프롬프트.md`](docs/03_AI_프롬프트.md)에 있다.

## 빠른 사용법

```bash
python3 rvasm.py examples/asm_example1.s          # -> examples/asm_example1.bin, .lst
python3 rvasm.py prog.s -o out.bin                # 출력 이름 지정
python3 rvasm.py prog.s --no-lst                  # 리스팅 생략
python3 tests/run_tests.py                        # 전체 자동 검증
```

오류가 하나라도 있으면 줄 번호와 함께 오류를 출력하고 `.bin` 을 만들지 않는다.

```
undefined_label.s:2: 오류: 정의되지 않은 라벨/심볼 'nowhere'
    j nowhere
```

## CPUlator 에서 실행하기

1. https://cpulator.01xz.net/?sys=rv32-de10-lite 접속
2. **File → Memory Contents → Load/Save Memory...**
3. Format: **Raw**, Start address: **10000** (hex) → **Load from file...** 로 `.bin` 선택
4. Registers 창에서 **pc 를 `00010000`** 으로 바꾼다 (값을 더블클릭해서 수정)
5. **Continue (F3)** 로 실행

## 레포 구성

| 경로 | 내용 |
|---|---|
| `rvasm.py` | 어셈블러 본체 |
| `examples/asm_example1~4.s` | 과제 동작 확인 예제 4개 (스톱워치, 반응 속도, 공 튀기기, 명령 해석기) |
| `examples/*.bin`, `*.lst` | 위 예제를 rvasm 으로 어셈블한 결과 (CPUlator 에 바로 로드 가능) |
| `tests/run_tests.py` | 자동 검증 스크립트 (PDF 기대값, 오류 처리, LLVM 비교) |
| `tests/compare_llvm.py` | rvasm 결과를 LLVM(llvm-mc + ld.lld) 결과와 바이트 단위로 비교 |
| `tests/all_insns.s` | 명령 56개 + 가상 명령 + 지시어를 모두 쓰는 검증용 소스 |
| `tests/pdf_listing.s`, `tests/pdf_example21.s` | 과제 PDF 19쪽·21쪽 예제 |
| `tests/errors/*.s` | 반드시 오류가 나야 하는 소스 14개 |
| `docs/01_설계와_동작.md` | 어셈블러 동작 디테일 (구조, 인코딩, li/la, 메모리 배치, 지시어, 오류) |
| `docs/02_검증_과정과_결과.md` | 검증 방법, 결과, 개발 중 문제와 수정 내역 |
| `docs/03_AI_프롬프트.md` | AI 에 준 초기 생성/검증 프롬프트 |

## 구현 범위

- **CPU 명령 56개**: RV32I 40 (R 10, I 15, S 3, B 6, U 2, J 1, ecall/ebreak/fence) + M 8 + Zicsr 6 + mret, wfi
- **가상 명령**: `li la mv nop not neg j jr call ret jal(1개 인자) jalr(1개 인자) beqz bnez bltz bgez blez bgtz bgt ble bgtu bleu seqz snez sltz sgtz csrr csrw csrs csrc csrwi csrsi csrci`
- **지시어 11개**: `.text .data .bss .globl(.global) .equ .byte .half .word .ascii .asciz .space .align`
- **수식**: `+ - * / % << >> & | ^ ~ ( )` , 문자 상수(`'A'`, `'\n'`) — 예제에서 `(1 << IRQ_TIMER) | (1 << IRQ_KEY)`, `-'a' + 10` 같은 식을 쓰기 때문에 지원
- **미리 정의된 심볼**: `TEXT_START _data_start _bss_start _bss_end _stack_top`
- **CSR 이름**: `mstatus mie mtvec mscratch mepc mcause mtval mip mhartid` (그 외는 숫자로)

## 검증 결과 요약

`python3 tests/run_tests.py` → **33 통과, 0 실패**

- 과제 PDF 의 인코딩 예시 (`sw t0, 8(sp)` = `0x00512423`, `beq` = `0x00B50463`, li/la 보정, 19쪽 리스팅 13워드) 모두 일치
- 오류 소스 14개 모두 오류 처리 + `.bin` 미생성
- 예제 4개와 `all_insns.s` 의 출력이 LLVM 으로 만든 기준 바이너리와 **바이트 단위로 완전히 일치**

자세한 내용은 [`docs/02_검증_과정과_결과.md`](docs/02_검증_과정과_결과.md).
