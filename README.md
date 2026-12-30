## GCC M68K Assembler Optimizer

Experimental optimizer for m68000 assembly.

Only useful for the [SGDK](https://github.com/Stephane-D/SGDK) framework (with latest updates in main repo), 
which builds a m68k elf artifact prio to the final binary rom artifact.

Features:
- Pattern matching peephole optimizer.
- Multiplication and Division optimization when higher word IS NOT important and where it IS important.
- Static data flow analysis for register liveness: free-after-use and non-used registers.
- Branch instruction size reduction when target label is inside the [-127,128] bytes address range.
- Optimize null check on dereferenced memory.
- Remove redundant tst operation after register allocation setting CC flags.
- Instructions re ordering when possible to match a given pattern.
- Best cost based choice in `movem` optmizations when registers are not in order.
- Exploit address register sign extension.
- Exploit address loading by a constant offset from another address register already loaded.
- Local backward search for registers holding 0 to be used for rapidly clearing memory and all or part of a register.
- Multiple lines span optimizations: up to 8 lines for pattern matching optimizations.
- Many more optimizations.
- See the full list of patterns in [patterns.md](patterns.md "patterns.md").

This python script is intended to be executed by gcc plugin feature at `PLUGIN_FINISH` phase, which is 
the last opportunity we have to access assembly code before exiting gcc and start the linking phase.

At `PLUGIN_FINISH` phase we can access the m68k assembly code (in MIT Syntax AT&T-style) generated from all the **.c units** in our project 
and those by the **SGDK** library, including the inline asm blocks (omitted by default but is configurable). Assembly units **.s, .S, .asm** are excluded from this phase.

The optimizations depend heavily on the project you run on it. On some, it saves 1% of CPU per frame 
(approximately 2 scanlines), which is a sign that the project's hot path might be better rewritten in asm (if not already).

See [optimize_lst.py](optimize_lst.py "optimize_lst.py") at header section for a list of all the switches the optimizer provides for more cycles squishing.

These are five of my projects for which I use the optimizer as a test base.
The next picture outlines how many optimization patterns were applied on each of them.

![stats.jpg](stats.png?raw=true "stats.png")

### Sources

https://gist.github.com/flamewing/ad17bf22875be36ad4ae26f159a94f8b  
http://www.easy68k.com/paulrsm/doc/asp68k6.txt  
https://mikro.naprvyraz.sk/docs/Optimize/68OPT.TXT  
http://preserve.mactech.com/articles/mactech/Vol.08/08.02/Efficient68000/index.html  
http://www.easy68k.com/paulrsm/doc/trick68k.htm  
https://wiki.neogeodev.org/index.php?title=Optimization  
http://www.ibaug.de/vasm/doc/vasm.pdf  
http://www.csua.berkeley.edu/~muchandr/m68k  
https://github.com/Samuel-DEVULDER/popt  
https://github.com/PeyloW/gcc-15-experimental-build/blob/main/M68K_OPTIMIZATIONS.md  
Custom patterns found from gcc -S outputs

### Build gcc and the plugin

First, build gcc m68k toolchain with plugin support enabled. This is straight forward on Linux systems, 
even on WSL (Windows Subsytem for Linux), but impossible on Windows systems (I couldn't build it yet).  
Use script [build_gcc.sh](build_gcc.sh "build_gcc.sh") (or [build_gcc_mingw64_windows.sh](build_gcc_mingw64_windows.sh "build_gcc_mingw64_windows.sh") **WIP**).  
Add the toolchain into your PATH so SGDK can see it, and also to correctly build the plugin in next step.

Then, compile the gcc plugin `optimizer_plugin.c` responsible to execute the python script over the 
generated assembly code. See script [build_plugin.sh](build_plugin.sh "build_plugin.sh") 
(or [build_plugin_mingw64_windows.sh](build_plugin_mingw64_windows.sh "build_plugin_mingw64_windows.sh") **WIP**).  
This will create `optimizer_plugin.so`/`optimizer_plugin.dll` file. Move it into SGDK's `tools` folder.  
Move `optimize_lst.py` and `optimize_mul_patterns.py` files into SGDK's `tools` folder.

Optionally, build SGDK. You can use script [build_sgdk.sh](build_sgdk.sh "build_sgdk.sh").  
This step is not required if you have your SGDK already built/installed. Then you can rely SGDK's `makefile.gen` will take 
the new *m68k-elf-* binaries added to the PATH in previous step.

### Execution
- Open SGDK's `makefile.gen`:
  - Add next lines somewhere after the definition of **OUT_DIR** variable and before the **.PHONY** rules:  
    ```
	PLUGIN_PEEPHOLES_PARAMS := -fplugin=$(GDK)/tools/optimizer_plugin.so -fplugin-arg-optimizer_plugin-disable=0 -fplugin-arg-optimizer_plugin-keep-files=0
	PLUGIN_SYMBOLS_OPTIMIZED_PARAMS := $(PLUGIN_PEEPHOLES_PARAMS) -fplugin-arg-optimizer_plugin-symbols-opt-path=$(OUT_DIR)/symbol_opt.txt
	PLUGIN_SYMBOLS_CANONICAL_OPTIMIZED_PARAMS := $(PLUGIN_SYMBOLS_OPTIMIZED_PARAMS) -fplugin-arg-optimizer_plugin-symbols-canonical-path=$(OUT_DIR)/symbol_canonical.txt
	```
  - Replace the rule for `$(OUT_DIR)/rom.out` as next:  
    ```
	ifneq ($(PLUGIN_PEEPHOLES_PARAMS),)
    $(OUT_DIR)/rom.out: $(OUT_DIR)/sega.o $(OUT_DIR)/cmd_ $(LIBMD)
		@$(MKDIR) -p $(dir $@)
		@$(RM) -f $(OUT_DIR)/symbol_opt.txt
		@$(RM) -f $(OUT_DIR)/symbol_canonical.txt
		$(CC) $(PLUGIN_PEEPHOLES_PARAMS) -m68000 $(GCC_B) -n -T $(GDK)/md.ld -nostdlib $(OUT_DIR)/sega.o @$(OUT_DIR)/cmd_ $(LIBMD) $(LIBGCC) -o $(OUT_DIR)/rom.out -Wl,--gc-sections -flto -flto=auto -ffat-lto-objects -Wl,--relax -flto-partition=one
		$(NM) $(LTO_PLUGIN) -n -l $(OUT_DIR)/rom.out > $(OUT_DIR)/symbol_opt.txt
		$(CC) $(PLUGIN_SYMBOLS_OPTIMIZED_PARAMS) -m68000 $(GCC_B) -n -T $(GDK)/md.ld -nostdlib $(OUT_DIR)/sega.o @$(OUT_DIR)/cmd_ $(LIBMD) $(LIBGCC) -o $(OUT_DIR)/rom.out -Wl,--gc-sections -flto -flto=auto -ffat-lto-objects -Wl,--relax -flto-partition=one
		$(NM) $(LTO_PLUGIN) -n -l $(OUT_DIR)/rom.out > $(OUT_DIR)/symbol_canonical.txt
		$(CC) $(PLUGIN_SYMBOLS_CANONICAL_OPTIMIZED_PARAMS) -m68000 $(GCC_B) -n -T $(GDK)/md.ld -nostdlib $(OUT_DIR)/sega.o @$(OUT_DIR)/cmd_ $(LIBMD) $(LIBGCC) -o $(OUT_DIR)/rom.out -Wl,--gc-sections -flto -flto=auto -ffat-lto-objects -Wl,--relax -flto-partition=one
		@$(RM) -f $(OUT_DIR)/symbol_opt.txt
		@$(RM) -f $(OUT_DIR)/symbol_canonical.txt
		@$(RM) $(OUT_DIR)/cmd_
    else
    $(OUT_DIR)/rom.out: $(OUT_DIR)/sega.o $(OUT_DIR)/cmd_ $(LIBMD)
    	@$(MKDIR) -p $(dir $@)
    	$(CC) -m68000 $(GCC_B) -n -T $(GDK)/md.ld -nostdlib $(OUT_DIR)/sega.o @$(OUT_DIR)/cmd_ $(LIBMD) $(LIBGCC) -o $(OUT_DIR)/rom.out -Wl,--gc-sections -flto -flto=auto -ffat-lto-objects -Wl,--relax -flto-partition=one
    	@$(RM) $(OUT_DIR)/cmd_
    endif
    ```
- Make sure python 3.10+ is in your PATH.
- Build your project:
  - `make -f $GDK/makefile.gen release -j1`

You can find me in the SGDK Discord server: https://discord.gg/xmnBWQS

## GCC 15.2.0 experimental build

The script [build_gcc_15.2.0_m68k_experimental_v2.sh](build_gcc_15.2.0_m68k_experimental_v2.sh "build_gcc_15.2.0_m68k_experimental_v2.sh") 
builds gcc-15.2.0 targeting m68k-elf using the optimizations added by **PeyloW** in this branch: https://github.com/th-otto/m68k-atari-mint-gcc/tree/mint/gcc-15-experimental-v2.  
The script is written to be executed on a Ubuntu shell console from WSL 2 (Windows Subsytem Linux).

This is the list of improvements made to the m68k backend: https://github.com/PeyloW/gcc-15-experimental-build/blob/main/M68K_OPTIMIZATIONS.md

Among many optimization features, it allows the use of gcc option `-mfastcall`.

As well as a function attribute:
```c
void __attribute__((fastcall)) func(u16 a, u16 b);
```

Unfortunatelly some of my projects crash, and others work well up to a point. So this experimental gcc 15.2.0 is not final.
You can go feature by feature (see _PeyloW_ github repo) and try diabling/enabling them to see which features work for your project.
