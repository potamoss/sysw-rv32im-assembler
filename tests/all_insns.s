# all_insns.s - 과제 표의 CPU 명령 56개 + 가상 명령 + 지시어를 모두 한 번씩 쓰는 검증용 소스
#   python3 tests/compare_llvm.py tests/all_insns.s  로 LLVM 결과와 바이트 비교

.equ LEDR, 0xFF200000
.equ BIG,  0x12345FFF
.equ N,    16
        .globl _start
        .text
_start:
# ---- R-type 정수 10 ----
        add   t0, a0, a1
        sub   t0, a0, a1
        sll   t0, a0, a1
        slt   t0, a0, a1
        sltu  t0, a0, a1
        xor   t0, a0, a1
        srl   t0, a0, a1
        sra   t0, a0, a1
        or    t0, a0, a1
        and   t0, a0, a1
# ---- M 확장 8 ----
        mul    s1, s1, t2
        mulh   s1, s1, t2
        mulhsu s1, s1, t2
        mulhu  s1, s1, t2
        div    a0, a0, a2
        divu   a0, a0, a2
        rem    a0, a0, a2
        remu   a0, a0, a2
# ---- I-type 산술 9 ----
        addi  sp, sp, -16
        slti  t0, t1, -2048
        sltiu t0, t1, 2047
        xori  t0, t1, -1
        ori   t0, t1, 0x7F
        andi  t0, t1, 0xF
        slli  t0, t1, 31
        srli  t0, t1, 1
        srai  t0, t1, 7
# ---- 로드 5 + jalr ----
        lb    t0, -1(a0)
        lh    t0, 2(a0)
        lw    ra, 12(sp)
        lbu   t0, 0(a0)
        lhu   t0, (a0)
        jalr  x0, 0(ra)
# ---- 스토어 3 ----
        sb    t0, 1(sp)
        sh    t0, -2(sp)
        sw    t0, 8(sp)
# ---- 분기 6 ----
back:   beq   a0, a1, fwd
        bne   a0, a1, back
        blt   a0, a1, fwd
        bge   a0, a1, back
        bltu  a0, a1, fwd
        bgeu  a0, a1, back
fwd:
# ---- U / J ----
        lui   t0, 0xFF200
        auipc t1, 0
        jal   ra, func
        jal   x0, fwd
# ---- 시스템 3 ----
        ecall
        ebreak
        fence
# ---- CSR 6 + mret + wfi ----
        csrrw  t0, mtvec, t1
        csrrs  t0, mstatus, x0
        csrrc  t0, mie, t1
        csrrwi t0, mscratch, 5
        csrrsi x0, mstatus, 8
        csrrci x0, mstatus, 8
        csrrs  t0, 0x342, x0
        mret
        wfi
# ---- 가상 명령 ----
        li    t0, 5
        li    t0, -2048
        li    t0, 2048
        li    t0, BIG
        li    t1, LEDR
        li    t2, 0x80000000 | N
        li    a0, 'A'
        li    a1, 0b1010101010
        li    a2, (1 << 16) | (1 << 18)
        li    a3, 0x7FFFFFFF
        li    a4, -1
        li    a5, 0x1000
        la    a0, msg
        la    a1, table
        mv    a0, a1
        nop
        not   t0, t1
        neg   t0, t1
        j     fwd
        jr    t0
        call  func
        jal   func
        beqz  a0, fwd
        bnez  a0, fwd
        bltz  a0, fwd
        bgez  a0, fwd
        blez  a0, fwd
        bgtz  a0, fwd
        bgt   a0, a1, fwd
        ble   a0, a1, fwd
        bgtu  a0, a1, fwd
        bleu  a0, a1, fwd
        seqz  t0, t1
        snez  t0, t1
        sltz  t0, t1
        sgtz  t0, t1
        csrr  t0, mcause
        csrw  mtvec, t0
        csrs  mie, t0
        csrc  mie, t0
        csrsi mstatus, 8
        csrci mstatus, 8
        csrwi mscratch, 31
        addi  a0, a0, -'a' + 10
        lw    t0, N(sp)
func:   ret

        .data
msg:    .asciz "hi\n\t\"x\"\\"
        .align 2
table:  .word fwd, func, back
cnt:    .word -1, 0xFFFFFFFF, N * 4
flags:  .byte 1, 0, 255, -128, 'Z'
        .align 1
period: .half 100, 250, -1, 0xFFFF
raw:    .ascii "ab", "cd"
        .align 4
end:    .word 0x12345678
