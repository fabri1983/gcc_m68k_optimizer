#!/bin/sh
# Apply __attribute__((stackabi)) (through the STACKABI macro) to the SGDK functions
# that are implemented in assembly (.s/.S/.asm), or that are C functions called from
# assembly with the stock stack-based ABI.
#
# Needs a GCC built with NewABI_gcc_13.2.0.patch.
# Written against SGDK master d63c5bd. Works on LF and CRLF files, safe to run twice.
#
# Usage (in WSL):
#   chmod +x apply_stackabi_sgdk.sh
#   sh apply_stackabi_sgdk.sh [path/to/SGDK] [--no-isr-fix]
# NOTE: this script is executed from build_sgdk.sh

set -eu

SGDK_DIR=.
ISR_FIX=1
for arg in "$@"; do
  case "$arg" in
    --no-isr-fix) ISR_FIX=0 ;;
    *) SGDK_DIR=$arg ;;
  esac
done

cd "$SGDK_DIR"
[ -f inc/types.h ] || { echo "inc/types.h not found: '$SGDK_DIR' is not an SGDK directory" >&2; exit 1; }

CR=$(printf '\r')

# ----------------------------------------------------------------------------
# 1) Prototypes (and function typedefs) that get STACKABI added at the end.
#    Format: <file> <function> [<function> ...]
# ----------------------------------------------------------------------------
PROTOTYPES='
inc/bmp.h        BMP_setPixelsFast_V2D BMP_setPixels_V2D BMP_setPixelsFast BMP_setPixels BMP_clipLine BMP_drawLine BMP_isPolygonCulled BMP_drawPolygon
src/bmp.c        clearBitmapBuffer copyBitmapBuffer
src/dma.c        flushQueue
inc/kdebug.h     KDebug_Halt KDebug_Alert KDebug_AlertNumber KDebug_StartTimer KDebug_StopTimer
inc/maths3D.h    M3D_transform M3D_project_f16 M3D_project_s16 M3D_buildMat3D
inc/memory.h     memset memsetU16 memsetU32 memcpy
inc/sram.h       SRAM_readWord SRAM_readLong SRAM_writeWord SRAM_writeLong
inc/sys.h        SYS_assertReset SYS_reset SYS_hardReset SYS_getStackPointer SYS_getInterruptMaskLevel SYS_setInterruptMaskLevel SYS_getAndSetInterruptMaskLevel
inc/task.h       TSK_init TSK_userSet TSK_stop TSK_superPost TSK_superPend TSK_userYield
inc/tools.h      qsort aplib_unpack lz4w_unpack _comparatorCallback
inc/vdp.h        VDP_setAutoInc
inc/vdp_tile.h   VDP_loadBMPTileData
sample/benchmark/src/math_test.c  bench_add8reg bench_add16reg bench_add32reg bench_add8mem bench_add16mem bench_add32mem bench_mulu bench_muls bench_divu bench_divs
'

# ----------------------------------------------------------------------------
# 2) Definitions of C functions called from assembly with stack arguments.
#    A trailing attribute is not valid on a function definition, so STACKABI is
#    put in front of the return type.
#    Format: <file> <function> [<function> ...]
# ----------------------------------------------------------------------------
DEFINITIONS='
src/vdp.c        VDP_setAutoInc
src/maths3D.c    M3D_buildMat3D
'

# ----------------------------------------------------------------------------
# 0) types.h: define the STACKABI macro first
# ----------------------------------------------------------------------------
add_macro() {
  if grep -q '^#define STACKABI' inc/types.h; then
    echo "inc/types.h: STACKABI already defined"
    return
  fi
  grep -q '^typedef void VoidCallback(void);' inc/types.h || {
    echo "inc/types.h: VoidCallback typedef not found" >&2;
    exit 1;
  }

  eol=
  grep -q "$CR" inc/types.h && eol=$CR
  tmp_macro=$(mktemp)
  tmp_out=$(mktemp)
  {
    printf '/**%s\n' "$eol"
    printf ' *  \\brief%s\n' "$eol"
    printf ' *      Marks a function (or function type) as using the standard stack based m68k ABI%s\n' "$eol"
    printf ' *      (arguments on the stack, result in D0, D2/D3/A2 preserved).%s\n' "$eol"
    printf ' *      Needed for functions implemented in assembly, and for C functions called from assembly,%s\n' "$eol"
    printf ' *      when using a GCC patched to pass arguments in registers (__attribute__((stackabi))).%s\n' "$eol"
    printf ' *      Expands to nothing with a standard GCC.%s\n' "$eol"
    printf ' */%s\n' "$eol"
    printf '#if defined(__has_attribute)%s\n' "$eol"
    printf '#if __has_attribute(stackabi)%s\n' "$eol"
    printf '#define STACKABI    __attribute__((stackabi))%s\n' "$eol"
    printf '#endif%s\n' "$eol"
    printf '#endif%s\n' "$eol"
    printf '#ifndef STACKABI%s\n' "$eol"
    printf '#define STACKABI%s\n' "$eol"
    printf '#endif%s\n' "$eol"
    printf '%s\n' "$eol"
  } > "$tmp_macro"

  awk -v mf="$tmp_macro" '
    /^typedef void VoidCallback\(void\);/ && !done {
      while ((getline l < mf) > 0) print l
      done = 1
    }
    { print }' inc/types.h > "$tmp_out"
  cat "$tmp_out" > inc/types.h
  rm -f "$tmp_macro" "$tmp_out"
  echo "inc/types.h: added STACKABI macro"
}

# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
# add_proto <file> <name>: "type name(args);"  ->  "type name(args) STACKABI;"
add_proto() {
  file=$1; name=$2
  re="^[[:space:]]*(extern[[:space:]]+)?[A-Za-z_][A-Za-z0-9_[:space:]*]*[[:space:]*]${name}[[:space:]]*\\([^;{}]*\\)[[:space:]]*;[[:space:]]*\$"
  n=$(grep -cE "$re" "$file" || true)
  if [ "$n" -eq 0 ]; then
    if grep -qE "[[:space:]*]${name}[[:space:]]*\\(.*\\)[[:space:]]*STACKABI[[:space:]]*;" "$file"; then
      echo "  $file: $name already done"; return
    fi
    echo "  $file: prototype of '$name' not found" >&2; exit 1
  fi
  [ "$n" -eq 1 ] || { echo "  $file: '$name' matches $n prototypes, expected 1" >&2; exit 1; }
  sed -i -E "/$re/ s/\\)[[:space:]]*;([[:space:]]*)\$/) STACKABI;\\1/" "$file"
  echo "  $file: $name"
}

# add_def <file> <name>: "type name(args)"  ->  "STACKABI type name(args)"
add_def() {
  file=$1; name=$2
  re="^[A-Za-z_][A-Za-z0-9_[:space:]*]*[[:space:]*]${name}[[:space:]]*\\([^;]*\$"
  if grep -qE "^STACKABI[[:space:]].*[[:space:]*]${name}[[:space:]]*\\(" "$file"; then
    echo "  $file: $name (definition) already done"; return
  fi
  n=$(grep -cE "$re" "$file" || true)
  [ "$n" -eq 1 ] || { echo "  $file: definition of '$name' matches $n lines, expected 1" >&2; exit 1; }
  sed -i -E "/$re/ s/^/STACKABI /" "$file"
  echo "  $file: $name (definition)"
}

# run_table <function> <table>
run_table() {
  fn=$1
  printf '%s\n' "$2" | while read -r file names; do
    [ -n "$file" ] || continue
    [ -f "$file" ] || { echo "$file: file not found" >&2; exit 1; }
    for name in $names; do
      "$fn" "$file" "$name"
    done
  done
}

# ----------------------------------------------------------------------------
# run
# ----------------------------------------------------------------------------
add_macro

echo "Adding STACKABI to prototypes..."
run_table add_proto "$PROTOTYPES"

echo "Adding STACKABI to definitions called from assembly..."
run_table add_def "$DEFINITIONS"

# ----------------------------------------------------------------------------
# 3) Interrupt/exception wrappers written in assembly save only d0-d1/a0-a1 around
#    the user callbacks. With the register ABI, d2/d3/a2 are call-clobbered, so
#    they have to be saved as well.
# ----------------------------------------------------------------------------
if [ "$ISR_FIX" -eq 1 ]; then
  echo "Saving d2/d3/a2 in the interrupt and exception wrappers..."
  for f in src/boot/sega.s src/error_a.s; do
    [ -f "$f" ] || { echo "$f: file not found" >&2; exit 1; }
    sed -i \
      -e 's|movem\.l %d0-%d1/%a0-%a1,-(%sp)|movem.l %d0-%d3/%a0-%a2,-(%sp)|' \
      -e 's|movem\.l (%sp)+,%d0-%d1/%a0-%a1|movem.l (%sp)+,%d0-%d3/%a0-%a2|' "$f"
    echo "  $f"
  done
fi

echo "Done."
