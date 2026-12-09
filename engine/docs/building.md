# Building from source

Windows 10 or later, an x86-64 CPU with SSE4.2, and a GPU with Vulkan 1.3 and `VK_EXT_external_memory_host`. The
default build targets x86-64-v3 (AVX2/FMA); a CPU without them builds with `--cpu v2` instead and runs slower (see
"Build"). Allow about 60 GB for the work folder. Extraction wants about 55 GB free while it runs and keeps about 35 GB
afterwards.

Players who only want to play use the [Kalamar launcher](../../launcher/README.md) instead: its install wizard builds
the game on their machine without this toolchain. Kalamar's target is *Splatoon 3* ("Building Splatoon 3" below); the
"Build" section describes the upstream's *Tears of the Kingdom* targets, whose steps the Splatoon 3 section refers to.

## Toolchain

Versions are the ones the build was verified with; newer patch releases are fine.

| Tool | Version | Install | Used for |
|---|---|---|---|
| MSYS2 UCRT64 | clang/lld 23.1.3 | msys2.org installer to `C:\msys64`, packages below | compiling the generated C and the runtime |
| Visual Studio Build Tools | 2026, C++ workload, Windows SDK 10.0.26100 | winget `Microsoft.VisualStudio.BuildTools` with `--add Microsoft.VisualStudio.Workload.VCTools --includeRecommended` | the linker .NET NativeAOT calls |
| .NET SDK | 10.0 | winget `Microsoft.DotNet.SDK.10` | the shader translator (`totk_xlate.exe`) |
| Vulkan SDK | 1.4.363 | winget `KhronosGroup.VulkanSDK` | validation layers, `vulkaninfo` |
| uv | 0.13 | standalone installer from astral.sh | the two Python environments |
| hactool | 1.4.0 @ `1d64a83` | `.venv\Scripts\python tools\build_hactool.py`, see below | NCA and update extraction |

MSYS2 packages, after `pacman -Syuu` (run it twice; the first pass updates the core and exits):

```sh
pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-{clang,lld,ninja,gcc,make,pkgconf,sdl3,opus,libvpx,zstd,vulkan-devel,\
vulkan-memory-allocator,vulkan-validation-layers,shaderc,spirv-tools} base-devel git unzip
```

`ffmpeg` from MSYS2 is a GPLv3 build and is never linked; the movies go through libvpx.

PATH:

- Add `C:\Program Files (x86)\Microsoft Visual Studio\Installer` to the user PATH: NativeAOT needs `vswhere.exe`, or
  the publish fails at the link step (MSB3073).
- Another `cmake` or `ninja` earlier on PATH (a 32-bit winlibs MinGW, for example) is picked up by accident. The build
  scripts call Ninja from `C:\msys64\ucrt64\bin` themselves; from a shell, put `C:\msys64\ucrt64\bin` first.

### hactool

`tools/build_hactool.py` fetches SciresM/hactool at `1d64a83` into `toolchain\src\hactool`, applies the four patches in
`tools/hactool/` and builds a static `toolchain\hactool\hactool.exe` with MSYS2 UCRT64 gcc (a few seconds):

- `portable.patch`: the parts of MacNativeGames' `build_hactool()` that run on Windows, the `MNG_TITLE_KEYS` variable and
  the two BKTR fixes in `nca.c` for the subsection table padding and the subsection layout of newer cumulative updates;
- `unicode.patch`: a manifest with `<activeCodePage>UTF-8</activeCodePage>`, so paths under a non-ASCII user profile
  reach it intact;
- `mbedtls-asm-clobbers.patch`: the `memory` and `cc` clobbers the bundled mbedtls 2.6.1's x86-64 multiply asm lacks.
  Without them a clang build (the Linux release) fails every RSA signature check and the update merge stops.
- `range.patch`: an input can be a byte range of a bigger file. `HACTOOL_INPUT_RANGE` and `HACTOOL_BASENCA_RANGE`
  (`<offset>:<size>`, decimal bytes) make hactool read the update and base Program NCAs where they lie inside the NSP
  files; every seek goes through `range_fseeko64` (`range.c`), and hactool prints one `in place at offset` line per
  range. The launcher's install wizard merges the RomFS this way (`launcher/kit-tools/s3_merge.py --in-place`): no 12 GB copy of the NCAs,
  12 GB less free space needed. Without the variables nothing changes.

hactool reads `-k <prod.keys>`; MSYS2 shells set `HOME`, which hides its default key location, so pass `-k` there.

## Build (the upstream's Tears of the Kingdom targets)

From `engine/`, in PowerShell. Every step that depends on the game version takes it as `<ver>`: `v143` for
1.4.3, `v121` for 1.2.1 or `v110` for 1.1.0. The tools default to `v121` when `--version` is left out. Saves load on any
of them.

1. Python environments (once). `.venv` runs the lifter and the build; `.venv-py314` runs the extraction scripts, which
   need the stdlib `compression.zstd` of Python 3.14:

   ```powershell
   uv venv --python 3.12 .venv
   uv pip install --python .venv/Scripts/python.exe -r tools/requirements.txt
   uv venv --python 3.14 .venv-py314
   uv pip install --python .venv-py314/Scripts/python.exe -r tools/requirements-py314.txt
   ```

2. Copy `config.example.toml` to `config.local.toml` and set the paths to your base game, the update and your console's
   keys file. `config.local.toml` is ignored by git. The tools read the keys file themselves.

3. Extract and verify. This writes `build\extracted\v0` (1.0.0) and `build\extracted\<ver>` for each update in
   `updates`, identified by its hash; a hash mismatch stops the run. With another `[work] dir` in `config.local.toml`,
   `extracted` goes there instead, and `build_game.py` reads the ExeFS and RomFS from there:

   ```powershell
   .venv-py314\Scripts\python tools\extract.py
   ```

4. Shader translator (no game files; again after a change to its sources, and `tools\make_release.py` stops on an older
   one). This publishes `build\xlate\totk_xlate.exe`:

   ```powershell
   .venv\Scripts\python tools\build_xlate.py
   ```

5. Lift the modules to C, write the RomFS overlay (the frame-rate fix), then compile and link
   `build\<ver>\totk.exe`:

   ```powershell
   .venv\Scripts\python recomp\gen.py --exefs build\extracted\<ver>\exefs --out generated\<ver> --patches recomp\patches-<ver>.txt
   .venv-py314\Scripts\python tools\make_romfs_patches.py --version <ver>
   .venv\Scripts\python tools\build_game.py --version <ver>
   ```

   `--cpu v2` targets x86-64-v2 (SSE4.2, no AVX2/FMA) for older CPUs; the default `v3` needs AVX2. The v2 build links
   `runtime/fma.c`, a correctly rounded software fma the FP lowering needs, and runs slower. Inline assembly,
   target attributes and intrinsics are not bound by `-march`, so a v2 build runs `tools/check_isa.py` over the runtime
   objects before it links: any AVX, BMI or other instruction above x86-64-v2 outside a function listed there as
   dispatched by a runtime CPU check stops the build.

   `gen.py` sizes its emit pool from the CPU count and the free memory; `--jobs N` sets it, and so does the environment variable `TOTK_LIFT_JOBS=N`, which the installer's lift step honors too (it has no `--jobs`). When a worker runs out of memory, the pool restarts with half the workers (`emit: out of memory with N workers, retrying with M`), down to one; only an out-of-memory error with one worker fails the step.

   Lifting takes about 15 s, a clean compile about 200 s on 24 threads; later builds recompile only what changed.
   A compiler cache in front of clang shortens it further: with `SCCACHE` set to an sccache executable, `build_game.py`
   writes it into the ninja file ahead of `cc`, and every lift rewrites the generated chunks with the same contents, so
   a second build of the same version hits all of their objects:

   ```powershell
   $env:SCCACHE = "path\to\sccache.exe"
   .venv\Scripts\python tools\build_game.py --version <ver>
   ```
   `--patches` builds in the frame-rate, resolution and other patch sets, switchable at run time. The link copies
   `SDL3.dll`, `libiconv-2.dll` and `libopus-0.dll` next to the exe.
   For Xbox button prompts, run `make_romfs_patches.py` twice more, with `--prompts xbox` and `--prompts xbox-label`:
   they write `build\<ver>\romfs-patches-xbox` and `romfs-patches-xbox-label` ([controls.md](controls.md), "Xbox
   button prompts"), which `build_game.py` copies next to `totk.exe` like `romfs-patches`. `--prompts pc` writes
   `romfs-patches-pc`, the keyboard and mouse prompts ([controls.md](controls.md), "PC button prompts").

   A build from source has no layouts for other shapes than 16:9. At an `output_res` such as 5120x1440 the game then
   draws the largest 16:9 size inside it (2560x1440) and the present adds bars, instead of a wide camera over a
   stretched HUD (`runtime/resolution.c`, `shape_fallback`). For the full shape make `romfs-patches-<w>x<h>` once per
   size: `make_romfs_patches.py --version <ver> --aspect <w>x<h> --out build\<ver>\romfs-patches-<w>x<h>` (the sizes
   the installer makes are `ASPECT_SIZES` in `installer/steps.py`); `build_game.py` copies every `romfs-patches*`
   folder next to `totk.exe`.

6. Prepare the shaders (once per build folder and translator). It needs `refs\MacNativeGames` (`tools\fetch_refs.sh`)
   for the shared shader list:

   ```powershell
   .venv-py314\Scripts\python tools\prepare_shaders.py build\<ver> --version <ver>
   ```

   Without this step the first launch compiles shaders and pipelines during play and stutters until the caches fill.
   The AMD driver keeps its pipeline cache per exe path and holds a limited amount: preparing another build folder can
   evict this one's. `totk.exe --warm-shaders` rebuilds it from the shader cache.
   When the driver's shader compiler crashes on a variant (NVIDIA 615.78.08 on an RTX 5080 does, upstream issue #30),
   `prepare_shaders.py` runs the driver step again with `--warm-shaders`, up to three times, without the variants the
   driver was building at the crash. `shader-prepare-skip.txt` next to the exe lists them with the GPU and driver
   version; they build at their first draw instead, another driver version builds them again, and so does deleting the
   file.

7. Run. The game keeps running when its window loses the focus (`assume_focus = 1` in `totk.ini`, the default; the
   Game tab switches it). With 0 it pauses, as it does on the Switch when Home is pressed.

   ```powershell
   build\<ver>\totk.exe
   ```

Settings live in `totk.ini` next to `totk.exe` ([totk.ini.example](../totk.ini.example) lists them). Saves go to
`build\profile` for `v121` and `build\profile-<ver>` for other versions (`build_game.py --profile` changes it).

### Portable folder

`.venv\Scripts\python tools\package_build.py --version <ver>` writes `build\<ver>-portable`, which runs on another of
your machines without MSYS2, Python or .NET. `romfs.bin` stays out unless you pass `--with-romfs`; otherwise put it in
`romfs\` next to the exe or point `KLM_ROMFS` at its folder. Run `totk.exe --prepare-shaders` once in the copied
folder. The folder holds code and data derived from your game: for your own machines only.

### Profile-guided build

`build_game.py --pgo <file>.profdata` compiles the generated code and the runtime at -O2 with an execution
profile, 6-12% shorter frames. Which build uses which profile, when to retrain, where and how to train and how to
measure a new profile: [pgo.md](pgo.md).

## Building Splatoon 3

Kalamar's target. The toolchain is the one above, and so are the Python environments (step 1 of "Build") and the
shader translator (step 4). The game's ExeFS and RomFS are extracted from your own Splatoon 3 files and passed by
explicit paths, as below; `config.local.toml` is not read.

`recomp/targets.py` lists the game builds the generator knows. `gen.py --target <name>` lifts the target's modules,
stops first when an ExeFS code module's SHA-256 or the program id in `main.npdm` is not the target's, uses its patch
table unless `--patches` names another, and writes `target.json` next to `layout.json`. The TotK targets are the
version names above (`v121`, `v143`, ...).

Splatoon 3 11.2.0 (`splatoon3-v1120`, program `0100C2500FC20000`) has `main` and `sdk` and no `subsdk`; its `sdk` and
`rtld` are byte for byte those of TotK 1.4.3. Its patch table holds spin waits only (`tools/spin_waits.py`); TotK's
tables do not apply.

Splatoon 3 11.3.0 (`splatoon3-v1130`) is built the same way from the base game and the 11.3.0 update: the commands
below with `splatoon3-v1130` and its own work folder. Its `sdk` and `rtld` are the same files; `main` was rebuilt, so
everything keyed on a `main` offset has a row per build: the spin waits (`recomp/patches-splatoon3-v1130.txt`, from
`tools/spin_waits.py` on the new `main`), the `--boot` values of `recomp/targets.py`, and the offsets the start scene
and the automatic match use (`runtime/splat3_addr.c`). 11.3.0's table also has the `fps60`, `mouse_native` and
`input_first` sets, and its row the gyro tuning and camera offsets of `runtime/mouse_native.c` and the gyro processor of
`runtime/input_first.c`, none carried to 11.2.0. That file also holds the tag the build's RomFS puts in the names of its
tables and message archives (`b20` for 11.2.0, `b30` for 11.3.0). A later build gets its rows from a known one with
`tools/port_offsets.py --old <known exefs> --new <new exefs> --code ... --data ... --string ... --patches <known
table>`: it matches the two builds' code and says for each offset where it went, how it was matched and whether the
match is certain. Its report holds offsets and counts only.

Splatoon 3 12.0.1 (`splatoon3-v1201`) is built the same way from the base game and the 12.0.1 update, in its own work
folder. This time `sdk` and `rtld` are other files as well (the game links SDK 22.2.11), so its spin waits come from
`tools/spin_waits.py` for both modules (`recomp/patches-splatoon3-v1201.txt`), and the `fps60`, `mouse_native` and
`input_first` sets are 11.3.0's carried to the new sites, with each call of a host function encoded again for the
patch page, which moved with the larger `main`. Its row of `runtime/splat3_addr.c` holds every offset of 11.3.0's
row, and the RomFS tag is `c00`. Some of the game's structures the start scene and the automatic match read moved in
12.0.1 (the scene states' plaza and lobby entries, the save's rule, the match record's player entries, the lobby's
abandoned flag) and the lobby's states from 11 up are numbered one higher: the row also holds those values, and a
row without them leaves the feature that needs them off. An offset `tools/port_offsets.py` cannot match with
certainty is settled by other evidence (callers, vtables, the code that registers a function) or left 0; the comment
above the rows says which and how. Run on 12.0.1: the probes above, `--boot`, `--probe-services`, the plaza in free
play and the test range by the start scene, the 60 fps set (the plaza at 45 to 47 frames a second on the PC measured,
against 22 to 24 with the set switched off, as 11.3.0 there), and scripted matches through a local relay
([auto-match.md](auto-match.md), "What was verified").

`build_game.py --version <target>` takes any target of `recomp/targets.py`. It writes the target into `modules.c`
(`rt_target`, `runtime/host.h`): the game family, the program id (GetInfo, save data, the `main.npdm` check of
`runtime/boot.c`), whether `sdk` is SDK 20.5's, whether the game links libmovie, and the `--boot` checks. Code that
knows TotK's addresses or data (player position, mouse camera, menu cursor, the TotK application of the Discord presence)
runs for TotK only (another target's presence: [settings.md](settings.md), "Discord presence"); the
`movie::Decoder` overrides apply only to a game with libmovie. A target without a hash for `main.npdm` is checked by
the program id in it. The RomFS needs no unpacking: `romfs.bin` with its `index.json` is what `runtime/romfs.c` reads.

```powershell
.venv\Scripts\python recomp\gen.py --exefs <splatoon3 exefs> --out <work>\lift --target splatoon3-v1120
.venv\Scripts\python tools\build_game.py --version splatoon3-v1120 --gen <work>\lift --out <work>\build `
    --exefs <splatoon3 exefs> --romfs <dir with romfs.bin and index.json> --profile <work>\userdata\profile
```

The network APIs answer as a console without a connection (`runtime/ov_offline.c`); the host has no DNS, TLS or HTTP
code. LAN play, off unless `KLM_LAN` is set, gives the game UDP sockets limited to the local subnet or to a relay's
virtual LAN ([lan-play.md](lan-play.md), [lan-relay-protocol.md](lan-relay-protocol.md)). The game draws its text, in
every language, with the fonts of its RomFS; it asks for the firmware's shared fonts (`tools/extract_fonts.py`) only
for characters those lack, as in some player names, and without them a host TrueType font stands in for them.

The executable is `splat3.exe` (the target's `exe`). The shader translator is the one of step 4; built outside the
checkout (`tools\build_xlate.py --out <dir>`), it is named by `KLM_XLATE`. Shaders are translated when a draw first
needs them and kept in the shader cache (`KLM_SHADER_CACHE`); there is no Splatoon 3 list for
`tools\prepare_shaders.py` yet, so the first run builds them in play.

Measured on an 8-core desktop CPU with 16 jobs: the compile takes about 14 minutes and 4.5 GiB at its peak, the link
2 s; `splat3.exe` is 340 MiB and the build folder 800 MiB. `--boot` passes.

Debugging a draw without RenderDoc (which captures only in capture mode: [controls.md](controls.md), "RenderDoc
capture"): `KLM_DUMP=w<seconds>` dumps the frame at that
world-clock time of a scripted run, with each pipeline's fixed-function state, textures, samplers and storage
(`runtime/vk_dump.c`); `KLM_SHDBG=<fs hash>[:nokill]` records, for each discard of that fragment shader, the operands of
its test and the texture, input and uniform values behind them per fragment, at the presents `KLM_SHDBG_AT` and
`KLM_SHDBG_FRAMES` choose, inside `KLM_SHDBG_RECT` every `KLM_SHDBG_STEP` pixels (`runtime/vk_shdbg.c`).

## Linux (in progress)

The runtime builds and runs on x86-64 Linux with a window, input and menu on SDL3 (`*_sdl.c`) in place of the Win32
files (`*_win.c`); `runtime/platform/linux.c` implements `platform.h`. Status: the selftest and the probes pass; 1.2.1
plays at 60 fps on RADV (RX 7800 XT) and NVIDIA (RTX 3060); 1.4.3 builds, probes and plays on RADV (RX 6600, and the
Vega 7 of a Ryzen 5 4600G at about 34 fps). Long play sessions and the Steam Deck itself are not verified yet.

Requirements:

- Linux 6.7 or later: the write watch uses userfaultfd write protection with `PAGEMAP_SCAN`. SteamOS 3.8 qualifies.
- A Vulkan 1.3 driver with `VK_EXT_external_memory_host` (RADV, NVIDIA).
- Packages on Arch:

  ```sh
  pacman -S --needed clang lld ninja make sdl3 opus libvpx zstd vulkan-headers vulkan-icd-loader \
      vulkan-validation-layers shaderc spirv-tools dotnet-sdk uv git
  ```

  Vulkan Memory Allocator is a single header (AUR `vulkan-memory-allocator`). Without it, `build_game.py` fetches the
  version the Windows release pins (3.4.0) into `toolchain/vma/` on first use and checks its hash.

The steps are the Windows ones with POSIX paths: `.venv/bin/python` in place of `.venv\Scripts\python`, and `totk` in
place of `totk.exe`. `build_game.py` takes clang, lld and Ninja from PATH (or the ones in `<dir>/bin` with
`--toolchain <dir>`) and links against the system libraries, with `libstdc++` static and an `$ORIGIN` rpath;
Runtime-library builds prefer `llvm-ar` from PATH and fall back to the system `ar` when that alias is unavailable;
an explicit `--toolchain` directory still supplies its own `bin/llvm-ar`.
`build_hactool.py` builds `hactool` with make. `tools/prepare_shaders.py` reads the shader list from
`refs/MacNativeGames` at `origin/HEAD`, which must be the pinned commit with its history (the list format changed later).

The probes open a window, so from an SSH session they need the desktop session's display, or they stop at `gpu 0
skipped: no graphics+compute+present queue family`: on Wayland `XDG_RUNTIME_DIR=/run/user/$(id -u)
WAYLAND_DISPLAY=wayland-1 SDL_VIDEODRIVER=wayland` (the socket name is in `$XDG_RUNTIME_DIR`), on X11 `DISPLAY=:0`.

Memory: on Windows the GPU imports guest memory and `GetWriteWatch` tracks the CPU's writes to it. On Linux,
re-protecting imported memory invalidates the driver's userptr buffer on every submit (about 1.3 ms per 16 MiB on
amdgpu), and importing pins the pages, which drops their write protection. Each CPU-visible pool therefore gets a
host-visible copy (shadow storage, `runtime/vk_memory.c`): the pages the CPU wrote go in before each submit, and the GPU's
writes come back at its fence. In play that costs about 0.2 ms a frame and doubles the memory of those pools (about
1.1 GB). `KLM_SHADOW=1` turns it on under Windows too, and so does RenderDoc's capture mode (`KLM_RDOC`). The Steam
Deck's RADV has `VK_EXT_external_memory_host` as well: the shadow copies are chosen for the measured cost above, not for
a missing extension. With shadow storage the extension is enabled where present but not required.

The Deck's GPU (Van Gogh) has no native ASTC, so its textures go through the compute decoder (`runtime/vk_astc.c`,
`KLM_ASTC`) as on desktop AMD GPUs without it; frame times measured there include it.

## Checks

Before a commit:

- `python tools/check_content.py`, from `engine/`: nothing game-derived is tracked. It is the check CI runs
  ([CONTRIBUTING.md](../CONTRIBUTING.md)).
- `build\<ver>\totk.exe --selftest`: layout, dispatch table and host-function registry, without game files.

A change to the button prompts (`tools/make_romfs_patches.py --prompts`, `tools/button_icons.py`) passes
`.venv-py314\Scripts\python tests\romfs_prompts_test.py`, which runs the tool on a RomFS it makes itself (no game
files); a change to the settings passes `totk.exe --probe-cfg` and `python tests\settings_doc_check.py`, which fails
when a setting is described neither in `totk.ini.example` nor in [settings.md](settings.md). A change to the mods' ExeFS patches
(`tools/exefs_patches.py`, `runtime/mods.c`, the `folded.txt` of `recomp/gen.py`) passes
`.venv\Scripts\python tests\exefs_patches_test.py`, which makes its own modules and runs `gen.py` on one with a jump
table (no game files), and `totk.exe --probe-mods`. A change to the cheat VM or the cheat opcode tables
(`runtime/cheats.c`, `tools/cheats.py`) passes `.venv\Scripts\python tests\cheats_vm_check.py`, which runs both on
cheats of its own with clang from PATH (`--cc` names another).

The lifter (`recomp/`) and the CPU headers (`runtime/cpu.h`, `runtime/simd.h`) are checked against Unicorn. Every lifter
change passes these, all run with `.venv`:

| Test | Checks | Game files |
|---|---|---|
| `tests\diff\lift.py` | instructions sampled from the extracted modules; `--coverage` lists every word the lifter rejects or traps | yes |
| `tests\diff\simd.py` | the whole FP/SIMD encoding space | no |
| `tests\diff\atomic.py` | exclusive load/store sequences and ARMv8.1 atomics | no |
| `tests\diff\func.py` | whole functions as the generator emits them, loops, jump tables and calls included (calls go to a stub that checks the registers at the call) | yes |
| `tests\flags_check.py` | the function-local flag helpers of `runtime\cpu.h` against its packed ones | no |
| `tests\excl_mt.py` | the exclusive monitor helpers under contention and after another thread's store, on several threads; the ABA case is a known gap, reported only (`--strict-aba` fails on it; [pr-review-kit/04-knowledge.md](pr-review-kit/04-knowledge.md), "Known open risks") | no |
| `tests\jumptables_check.py` | `recomp/jumptables.py` against a Unicorn oracle; must report 0 disagreements, on 1.4.3 too | yes |

A `--cpu v2` build passes the same differential tests with `--cflags=-march=x86-64-v2`; they compile `runtime/fma.c`
too, so they check the software fma the v2 build links rather than the C runtime's.

Runtime probes, each a mode of `totk.exe` (the list is at the top of `runtime/main.c`): `--probe-kernel`,
`--probe-vkexec`, `--probe-nvn-tex` and `--probe-shader` cover most runtime changes. `--probe-shader` and the draw
part of `--probe-vkexec` translate shaders of the census below: they look for `build/<ver>/shaders/jobs.json` of the
exe's own version first, then of the other one.

Shaders: `.venv-py314\Scripts\python tools\shader_census.py --version <ver> --translate` extracts every Maxwell shader
to `build\<ver>\shaders\` and runs it through the translator and `spirv-val`; failure groups go to `failures.txt`.
`tools\xlate_smoke.py` checks the translator alone, without game files.

## Reverse engineering (optional)

- Ghidra 12.1.2 with Adubbz's Ghidra-Switch-Loader in `toolchain\ghidra\` (JDK 21) opens the game modules (NSO).
- `tools\fetch_refs.sh` clones the upstream projects the engine builds on into `refs\`, read-only.
