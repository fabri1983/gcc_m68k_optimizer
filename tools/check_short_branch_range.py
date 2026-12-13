#!/usr/bin/env python3
"""
Loads an assembly file in gcc gas syntax, the one produced by the optimizer, and checks whether 
all bCC/jCC instructions with short suffix .s are within the short-branch (8-bit displacement) range.

Usage:
    python check_short_branch_range.py input.s
    python check_short_branch_range.py input.s --from-line 100 --to-line 180
"""

import argparse
import os
import re
import sys
from enum import Enum
from functools import lru_cache

# colorama is optional: fall back to no colors if it is not installed
try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init()
except ImportError:
    class _NoColor:
        def __getattr__(self, name):
            return ""
    Fore = _NoColor()
    Style = _NoColor()

# Identifier used in the error messages
THIS_INVOKE_ID = "--"

# How many bytes the short branch does span.
# NOTE: if you get error like next
#   /tmp/cccA4k6v.s:10923: Error: value -132 out of range
#   /tmp/cccA4k6v.s:10923: Error: value of ffffff7c too large for field of 1 byte at 0000742d
# then it means I didn't consider a gcc directive or alike which conflicts with the calculation of instruction size.
# Try to reduce the limits by 2 or 4 bytes and see if that helps.
MAX_BYTES_IN_8_BYTES_RANGE_BACKWARDS = 127-2  # subtract 2 for the short branch instruction size
MAX_BYTES_IN_8_BYTES_RANGE_FORWARDS = 128

# Set of comment prefixes commonly used at the start of a line
COMMENT_PREFIX_CHAR = frozenset({';', '*', '#', '|', '/'})

# Set of compiler info strings
compilerInfoEntries = frozenset({
    ".align", ".ascii", ".asciz", ".balign", ".balignw", ".balignl",
    ".bss", ".comm", ".data", ".even", ".extern", ".file", ".globl",
    ".hidden", ".ident", ".lcomm", ".lflags", ".local", ".section", ".size",
    ".string", ".swbeg", ".text", ".type", ".weak", ".zero", ".zerofill"
})

def containsCompilerInfo(line: str) -> bool:
    """
    Check if the line starts with any compiler info entry.
    """
    first_word = line.lstrip().split(None, 1)[0] if line.lstrip() else ""
    return first_word in compilerInfoEntries

# Set of compiler info strings
compilerDirectiveEntries = frozenset({
    ".byte", ".word", ".long", "dc.b", "dc.w", "dc.l", "ds.b", "ds.w", "ds.l",
    ".if", ".endif", ".macro", ".endm", ".rept", ".irept", ".endr", ".set"
})

def containsCompilerDirective(line: str) -> bool:
    """
    Check if the line starts with any compiler info entry.
    """
    first_word = line.lstrip().split(None, 1)[0] if line.lstrip() else ""
    return first_word in compilerDirectiveEntries

BSS_SECTION_REGEX = re.compile(
    r'^\s*'                # Optional leading whitespace
    r'\.section\s+'        # .section followed by at least one whitespace
    r'\.bss\b'             # ending with .bss
    # Eg:    .section    .bss
)

def parseConstantUnsigned(s_value: str) -> int:
    """
    Convert a string constant to an integer.
    Handles decimal, hexadecimal (0x, $), and binary (0b, %).
    Returns:
        For a literal int: Signed integer for decimal representation.
        For an hexa or binary number: Unsigned interpretation.
    """
    if s_value.startswith(('0x','0X','$')):
        return int(s_value[2:], 16) & 0xFFFFFFFF
    elif s_value.startswith(('0b','0B','%')):
        return int(s_value[2:], 2) & 0xFFFFFFFF
    else:
        return int(s_value)

FUNCTION_SIZE_CALCULATION_REGEX = re.compile(
    r'^\s*'                # Optional leading whitespace
    r'\.size\s+'           # .size followed by at least one whitespace
    r'[a-zA-Z_]'           # First character must be a letter or underscore
    r'[^,]*'               # Any word before a comma
    r',\s*'                # Comma followed by optional whitespace
    r'\.-[a-zA-Z_][0-9a-zA-Z_\.]*'  # Size calculation
    # Eg:    .size    game_loop, .-game_loop
)

# Table for opcode base sizes in words
INSTR_BASE_SIZES_IN_WORDS = {
    'abcd': 1, 'adda': 1, 'add': 1, 'addi': 1, 'addq': 1, 'addx': 1, 'and': 1, 'andi': 1, 'asl': 1, 'asr': 1,
    'bcc': 1, 'bchg': 1, 'bclr': 1, 'bcs': 1, 'beq': 1, 'bge': 1, 'bgt': 1, 'bhi': 1, 'bhs': 1, 'ble': 1, 'blo': 1,
    'bls': 1, 'blt': 1, 'bmi': 1, 'bne': 1, 'bpl': 1, 'bra': 1, 'bset': 1, 'bsr': 1, 'btst': 1, 'bvc': 1, 'bvs': 1,
    'chk': 1, 'clr': 1, 'cmpa': 1, 'cmp': 1, 'cmpi': 1, 'cmpm': 1,
    'dbcc': 1, 'dbcs': 1, 'dbeq': 1, 'dbf': 1, 'dbra': 1, 'dbge': 1, 'dbgt': 1, 'dbhi': 1, 'dbhs': 1, 'dble': 1, 'dblo': 1,
    'dbls': 1, 'dblt': 1, 'dbmi': 1, 'dbne': 1, 'dbpl': 1, 'dbt': 1, 'dbvc': 1, 'dbvs': 1,
    'djcc': 1, 'djcs': 1, 'djeq': 1, 'djf': 1, 'djra': 1, 'djge': 1, 'djgt': 1, 'djhi': 1, 'djhs': 1, 'djle': 1, 'djlo': 1,
    'djls': 1, 'djlt': 1, 'djmi': 1, 'djne': 1, 'djpl': 1, 'djt': 1, 'djvc': 1, 'djvs': 1,
    'divs': 1, 'divu': 1,
    'eor': 1, 'eori': 1, 'exg': 1, 'ext': 1,
    'jcc': 1, 'jcs': 1, 'jeq': 1, 'jge': 1, 'jgt': 1, 'jhi': 1, 'jhs': 1, 'jle': 1, 'jlo': 1, 'jls': 1, 'jlt': 1, 'jmi': 1,
    'jmp': 1, 'jne': 1, 'jpl': 1, 'jra': 1, 'jsr': 1, 'jvc': 1, 'jvs': 1,
    'lea': 1, 'link': 1, 'lsl': 1, 'lsr': 1, 'movea': 1, 'move': 1, 'movem': 2, 'movm': 2, 'movep': 2, 'moveq': 1,
    'muls': 1, 'mulu': 1,
    'nbcd': 1, 'neg': 1, 'negx': 1, 'not': 1, 'or': 1, 'ori': 1, 'pea': 1, 'rol': 1, 'ror': 1, 'roxl': 1, 'roxr': 1,
    'sbcd': 1, 'scc': 1, 'scs': 1, 'seq': 1, 'sf': 1, 'sge': 1, 'sgt': 1, 'shi': 1, 'shs': 1, 'sle': 1, 'slo': 1, 'sls': 1, 'slt': 1,
    'smi': 1, 'sne': 1, 'spl': 1, 'st': 1, 'suba': 1, 'sub': 1, 'subi': 1, 'subq': 1, 'subx': 1, 'svc': 1, 'svs': 1, 'swap': 1,
    'tas': 1, 'tst': 1, 'unlk': 1, 'nop': 1, 'rte': 1, 'rts': 1,
    # special ones:
    'illegal': 1, 'reset': 1, 'rtr': 1, 'stop': 2, 'trap': 1, 'trapv': 1
}

# Addressing mode extra words (per operand)
# Note: These are *extra* words beyond the opcode
MODE_EXTRA_SIZES_IN_WORDS = {
    'Dn': 0, 'An': 0, '(An)': 0, '(An)+': 0, '-(An)': 0,   # Register direct/indirect
    '(An,Xn)': 1, '(d16,An)': 1, '(d8,An,Xn)': 1,          # Displacement/index
    'ABS.w': 1, 'ABS.l': 2,                                # Absolute indirect
    '#imm.w': 1, '#imm.l': 2,                              # Immediate
    'encoded': 0,                                          # Encoded in the instruction
}

# d[0-7]
RE_Dn = re.compile(r'^%d[0-7]$')
# a[0-7], sp
RE_An = re.compile(r'^(%a[0-7]|%sp)$')
# (a[0-7]), (sp)
RE_An_paren = re.compile(r'^\((%a[0-7]|%sp)\)$')
# (a[0-7])+, (sp)+
RE_An_paren_plus = re.compile(r'^\((%a[0-7]|%sp)\)\+$')
# -(a[0-7]), -(sp)
RE_An_minus_paren = re.compile(r'^-\((%a[0-7]|%sp)\)$')
# (a[0-7]|pc,[ad][0-7][.s]), and all combinations
RE_An_Xn = re.compile(r'^\((%a[0-7]|%sp|%pc),(%[ad][0-7]|%sp)(\.[bwl])?\)$')
# d16[+-*N](a[0-7]|pc), and all combinations. ie: 20+2(a0)
RE_d16_An = re.compile(r'^(-?\d+(?:[\-\+\*]\d+)?|[0-9a-zA-Z_\.]+)\((%a[0-7]|%sp|%pc)\)$')
# d8[+-*N](a[0-7]|pc,[ad][0-7][.s]), and all combinations
RE_d8_An_Xn = re.compile(r'^(-?\d+(?:[\-\+\*]\d+)?|[0-9a-zA-Z_\.]+)\((%a[0-7]|%sp|%pc),(%[ad][0-7]|%sp)(\.[bwl])?\)$')
# Any label, function, or symbolName. ie: .L37, _loc1, memsetU16, xlt_all.0, context3D+12.l
RE_label_function_symbol = re.compile(r'^[a-zA-Z_\.][0-9a-zA-Z_\.]+(\.[bwl])?([\-\+]\d+)?(\.[bwl])?$')
# #symbolName[.s] ie: #xlt_all.0, #context3D+12.l
RE_imm_symbol = re.compile(r'^#[a-zA-Z_\.][0-9a-zA-Z_\.]+(\.[bwl])?([\-\+]\d+)?(\.[bwl])?$')
# value[.s]
RE_value_size = re.compile(r'^(-?\d+|0[xX][0-9a-fA-F]+)(\.[bwl])?$')
# #value[.s]
RE_imm_value = re.compile(r'^#(-?\d+|0[xX][0-9a-fA-F]+)(\.[bwl])?$')

bcc_or_jcc_instructions = {
    'bcc','bcs','beq','bge','bgt','bhi','bhs','ble','blo','bls','blt','bmi','bne','bpl','bvc','bvs',
    'jcc','jcs','jeq','jge','jgt','jhi','jhs','jle','jlo','jls','jlt','jmi','jne','jpl','jvc','jvs'
}

unconditional_short_instructions = {'bra','jra','bsr'}

def classify_operand(instr_op_base: str, op_size: str, operator: str) -> str | None:
    """
    Classify operand into addressing mode key for MODE_EXTRA_SIZES_IN_WORDS
    """
    operator = operator.strip()

    if RE_Dn.match(operator):
        return 'Dn'
    if RE_An.match(operator):
        return 'An'
    if RE_An_paren.match(operator):
        return '(An)'
    if RE_An_paren_plus.match(operator):
        return '(An)+'
    if RE_An_minus_paren.match(operator):
        return '-(An)'
    # Match (An,Xn[.bwl])
    if RE_An_Xn.match(operator):
        return '(An,Xn)'
    # Match d16(aN)
    if RE_d16_An.match(operator):
        return '(d16,An)'
    # Match d8(An,Xn[.bwl])
    if RE_d8_An_Xn.match(operator):
        return '(d8,An,Xn)'
    # Labels, functions, and symbols. gcc might add +-N[.wl]. Ie: ammoInventory[.bwl][+N][.l]
    if RE_label_function_symbol.match(operator):
        if op_size == 's':
            return 'encoded'  # The label is encoded inside the instr_op_base so is free
        if instr_op_base.startswith('db') or instr_op_base in bcc_or_jcc_instructions or instr_op_base in unconditional_short_instructions:
            return 'ABS.w'
        return 'ABS.l'
    # Symbol with starting #. gcc might add +-N[.wl]. Ie: #ammoInventory[.bwl][+N][.l]
    if RE_imm_symbol.match(operator):
        return 'ABS.l'
    # Value with size (ie: pea  1.w)
    if RE_value_size.match(operator):
        if operator.endswith(('.b','.w')):
            return 'ABS.w'
        return 'ABS.l'
    # Immediate value
    if match := RE_imm_value.match(operator):
        if instr_op_base in {'addq','moveq','subq','movem','movm'}:
            return 'encoded'  # The immediate operand is encoded inside the instr_op_base so is free
        elif operator.endswith(('.b','.w')):
            return '#imm.w'
        elif operator.endswith('.l'):
            return '#imm.l'
        if op_size in {'b','w'}:
            return '#imm.w'
        elif op_size == 'l':
            return '#imm.l'
        val = parseConstantUnsigned(match.group(1))
        if 0 <= val <= 65535:
            return '#imm.w'
        return '#imm.l'

    # Not considered:
    #   xN/xM... and xN-xM... which are part of movem
    # But they are encoded into the instr_op_base. So returning None won't add up in size calculation.
    #print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} {operator}")
    return None

def split_operands(operand_field: str) -> list[str]:
    """Split operand field into operands, ignoring commas inside (...) or quotes."""
    ops: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in operand_field:
        if ch == '(':
            depth += 1
            cur.append(ch)
            continue
        if ch == ')':
            depth = max(0, depth - 1)
            cur.append(ch)
            continue
        if ch == ',' and depth == 0:
            op = ''.join(cur).strip()
            if op:
                ops.append(op)
            cur = []
            continue
        cur.append(ch)
    tail = ''.join(cur).strip()
    if tail:
        ops.append(tail)
    return ops

@lru_cache(maxsize=1 << 16)
def instruction_size(line_stripped: str) -> int:
    """
    Calculates the byte size of the instruction. It analyzes opcode and operands.
    """
    # Split opcode and operands
    parts = re.split(r'\s+', line_stripped, maxsplit=1)
    opcode = parts[0]
    operands = split_operands(parts[1]) if len(parts) > 1 else []

    # Strip size suffix for lookup
    opcode_components = opcode.split('.')
    instr_op_base = opcode_components[0]
    op_size = '' if len(opcode_components) == 1 else opcode_components[1]
    if instr_op_base not in INSTR_BASE_SIZES_IN_WORDS:
        print(f'Unknown opcode:\t{line_stripped}   op_code={opcode}  operands={operands}  instr_op_base={instr_op_base}  op_size={op_size}')
        return 0  # Unknown opcode

    # Instruction op base size
    size_words = INSTR_BASE_SIZES_IN_WORDS[instr_op_base]

    # Parse operands
    if operands:
        for operand in operands:
            mode = classify_operand(instr_op_base, op_size, operand)
            if mode:
                size_words += MODE_EXTRA_SIZES_IN_WORDS.get(mode, 0)

    # Convert words into bytes
    #print(f'{size_words*2}\t{line_stripped}   op_code={opcode}  operands={operands}  instr_op_base={instr_op_base}  op_size={op_size}')
    return size_words * 2

def is_size_directive_nearby_backwards(lines: list[str], i: int) -> bool:
    """
    If there is a .size directive in the previous N lines.
    Eg:
    	.size	STACK_releaseAll, .-STACK_releaseAll
        .globl	_int_callback.lto_priv.0
        .hidden	_int_callback.lto_priv.0
        .set	_int_callback.lto_priv.0,STACK_releaseAll
    """
    # Scan backwards up to N lines
    N_lines = 20
    for k in range(i, max(0, i - N_lines) - 1, -1):
        if FUNCTION_SIZE_CALCULATION_REGEX.match(lines[k]):
            return True
    return False

class RangeScanDirection(Enum):
    FORWARD = "forward"
    BACKWARD = "backward"

def is_label_within_8_bytes_range(label: str, modified_lines: list[str], instr_line_idx: int) -> bool:
    """
    Checks if a label is within an 8-byte range (backwards or forwards).
    """
    target_label_def = label + ":"

    # Helper function to scan lines and check for label
    def check_if_label_is_in_range(target_lines: list[str], start_idx: int, end_idx: int, max_bytes: int, range_scan_direction: RangeScanDirection) -> bool:
        bytes_accum = 0
        i = start_idx
        rept_stack = []  # Stack to track nested .rept blocks
        variables = {}   # Dictionary to store variables defined with .set

        while i < end_idx:  # Forward scan
            line = target_lines[i]
            # Remove leading whitespaces for next checks. Trailing whitespaces were removed in an earlier stage
            stripped = line.lstrip()
            i += 1  # Advance to next line

            if stripped.startswith('#'):
                continue

            # Whenever we detect the first declaration of a .bss section we can stop the analysis
            if range_scan_direction == RangeScanDirection.FORWARD and BSS_SECTION_REGEX.match(line):
                return False

            # Handles .set directive. Eg: .set regs, 15
            # Save regs in a dictionary (or map).
            # Also handlex .set with arithmetic over the variable. Eg: .set regs, regs + 40 * 2
            if stripped.startswith('.set'):
                # Special case when gcc uses .set after the size calculation of a routine
                if is_size_directive_nearby_backwards(target_lines, i-2):
                    continue
                parts = stripped.split(',', 1)
                if len(parts) == 2:
                    var_name = parts[0].replace('.set', '').strip()
                    expr = parts[1].strip()

                    # Substitute variables in the expression with their values
                    for var, value in variables.items():
                        # Use word boundaries to ensure we match whole words only
                        expr = re.sub(r'\b' + re.escape(var) + r'\b', str(value), expr)

                    try:
                        result = eval(expr)
                        variables[var_name] = result
                    except:
                        print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} on evaluation of: {stripped}")
                continue

            # Skip lines inside .if block when it evaluates to false
            if stripped.startswith('.if'):
                condition_result = False
                if_condition_expr = stripped.replace('.if', '').strip()

                # Substitute variables in the condition expression with their values
                for var, value in variables.items():
                    # Use word boundaries to ensure we match whole words only
                    if_condition_expr = re.sub(r'\b' + re.escape(var) + r'\b', str(value), if_condition_expr)

                # Replace GNU AS logical operators with Python ones
                if_condition_expr = if_condition_expr.replace('&&', ' and ').replace('||', ' or ')

                try:
                    result = eval(if_condition_expr)
                    condition_result = bool(result)
                except:
                    print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} on evaluation of: {stripped}")

                if not condition_result:
                    if_count = 1
                    # Skip until corresponding .endif
                    while i < len(target_lines):
                        next_line = target_lines[i].strip()
                        i += 1  # Advance to next line
                        if next_line.startswith('.if'):
                            if_count += 1
                        elif next_line.startswith('.endif'):
                            if_count -= 1
                            if if_count == 0:
                                break
                    continue

            # Handles .rept directives
            if stripped.startswith('.rept'):
                rept_count_expr = stripped.replace('.rept', '').strip()

                # Substitute variables in the rept count expression with their values
                for var, value in variables.items():
                    # Use word boundaries to ensure we match whole words only
                    rept_count_expr = re.sub(r'\b' + re.escape(var) + r'\b', str(value), rept_count_expr)

                # Replace GNU AS logical operators with Python ones
                rept_count_expr = rept_count_expr.replace('&&', ' and ').replace('||', ' or ')

                try:
                    rept_count = eval(rept_count_expr)
                except:
                    print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} on evaluation of: {stripped}")
                    rept_count = 1  # Default to 1 if evaluation fails

                rept_stack.append({
                    'rept_count': rept_count,
                    'bytes_accum': 0
                })
                continue

            # Handles .endr directives
            if stripped.startswith('.endr') and rept_stack:
                current_rept = rept_stack[-1]
                rept_count = current_rept['rept_count']
                bytes_accum += rept_count * current_rept['bytes_accum']
                rept_stack.pop()
                
                # Stop if exceeding max bytes
                if bytes_accum > max_bytes:
                    print(f'Exceeded in {range_scan_direction} scan: {bytes_accum} > {max_bytes}')
                    return False
                
                continue

            # Check if this is the target label.
            # Only valid when target label is ahead of the branching instruction that triggered this analysis.
            if stripped.startswith(target_label_def):
                break

            instr_size = 0

            # Handles .byte, .word, .long directives
            if stripped.startswith('.byte'):
                instr_size = 1
            elif stripped.startswith('.word'):
                instr_size = 2
            elif stripped.startswith('.long'):
                instr_size = 4
            # Skip if it's a label or compiler info or directive
            elif stripped.endswith(':') or containsCompilerInfo(stripped) or containsCompilerDirective(stripped):
                pass  # Do nothing
            # Handles instruction size
            else:
                instr_size = instruction_size(stripped)

            # If we're inside a .rept block, track bytes for this block
            if rept_stack:
                current_rept = rept_stack[-1]
                current_rept['bytes_accum'] += instr_size
            # Otherwise just accumulate
            else:
                bytes_accum += instr_size

            # Stop if exceeding max bytes
            if bytes_accum > max_bytes:
                print(f'Exceeded in {range_scan_direction} scan: {bytes_accum} > {max_bytes}')
                return False

        # We can safely say that target label is within range
        return True

    # Option 1: Backward scan
    # We first find target_label_def position so from that location we can scan in forward fashion

    # A label further than this many lines can't be within MAX_BYTES_IN_8_BYTES_RANGE_BACKWARDS bytes.
    BACKWARD_SCAN_MAX_LINES_FOR_LABEL_DEF = 256

    start_idx = instr_line_idx
    end_idx = max(0, start_idx - BACKWARD_SCAN_MAX_LINES_FOR_LABEL_DEF)
    for i in range(start_idx, end_idx - 1, -1):  # Backwards scan to find the target label
        line = modified_lines[i]
        # Remove leading whitespaces for next checks. Trailing whitespaces were removed in an earlier stage
        stripped = line.lstrip()
        # If we found the target label definition then we only need to scan backwards
        if stripped.startswith(target_label_def):
            # Special case for infinite loops (like the one in VDP_resetScreen())
            if i == start_idx:
                return True  # target label is in range
            target_label_def_position = i
            # Now scan modified_lines in a forward fashion starting at the target_label_def position
            is_in_range = check_if_label_is_in_range(
                modified_lines,
                target_label_def_position + 1,
                len(modified_lines),
                MAX_BYTES_IN_8_BYTES_RANGE_BACKWARDS,  # branch instruction short size is already accounted in the constant
                RangeScanDirection.BACKWARD
            )
            return is_in_range

    # Option 2: Forward scan
    is_in_range = check_if_label_is_in_range(
        modified_lines,
        instr_line_idx,
        len(modified_lines),
        MAX_BYTES_IN_8_BYTES_RANGE_FORWARDS,
        RangeScanDirection.FORWARD
    )

    return is_in_range


def load_lines(path: str, from_line: int | None, to_line: int | None) -> list[str]:
    """
    Loads the file into a list of lines, with trailing whitespace removed
    (the scanner assumes that was already done). Optional 1-based, inclusive
    line limits select the window to analyze.
    """
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        lines = [ln.rstrip() for ln in f.read().splitlines()]
    start = (from_line - 1) if from_line else 0
    end = to_line if to_line else len(lines)
    return lines[start:end]


# Matches e.g. "    bne.s   .L37" or "    jeq.s  loop_end  | comment"
# Group 1: mnemonic, group 2: target label
SHORT_BRANCH_REGEX = re.compile(
    r'^(' + '|'.join(sorted(bcc_or_jcc_instructions)) + r')\.s\s+([^\s,;#|]+)'
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check whether short conditional branches (bCC.s) are within 8-bit range.")
    parser.add_argument("input_file", help="Assembly file to load")
    parser.add_argument("from_line", type=int, default=None,
                        help="First line (1-based) of the window to analyze")
    parser.add_argument("to_line", type=int, default=None,
                        help="Last line (1-based, inclusive) of the window to analyze")
    args = parser.parse_args()

    if not os.path.isfile(args.input_file):
        print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} File not found: {args.input_file}")
        return 2

    modified_lines = load_lines(args.input_file, args.from_line, args.to_line)
    line_offset = args.from_line if args.from_line else 1  # to report original file line numbers

    # Collect all short conditional branches: (index in modified_lines, mnemonic, target label)
    short_branches: list[tuple[int, str, str]] = []
    for idx, line in enumerate(modified_lines):
        # Do not read past the first .bss section
        if BSS_SECTION_REGEX.match(line):
            break

        stripped = line.lstrip()
        if not stripped or stripped[0] in COMMENT_PREFIX_CHAR:
            continue

        match = SHORT_BRANCH_REGEX.match(stripped)
        if match:
            short_branches.append((idx, match.group(1), match.group(2)))

    # Check each one
    out_of_range = 0
    for idx, mnemonic, label in short_branches:
        if not is_label_within_8_bytes_range(label, modified_lines, idx):
            out_of_range += 1
            print(f"{Fore.RED}[ERROR {THIS_INVOKE_ID}]{Style.RESET_ALL} "
                  f"line {idx + line_offset}: {mnemonic}.s {label} is out of short-branch range")

    print(f"Checked {len(short_branches)} short branch(es): "
          f"{out_of_range} out of range.")

    return 1 if out_of_range else 0


if __name__ == "__main__":
    sys.exit(main())