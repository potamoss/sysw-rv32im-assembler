# pdf_listing.s - 과제 PDF 19쪽 리스팅 예시를 그대로 옮긴 소스 (기대값과 비교)
.equ LEDR, 0xFF200000
.globl _start
.text
_start: li sp, _stack_top
        li t0, LEDR
        la t1, count
loop:   lw t2, 0(t1)
        addi t2, t2, 1
        sw t2, 0(t1)
        sw t2, 0(t0)
        j loop
.data
count:  .word 0
.bss
buf:    .space 128
