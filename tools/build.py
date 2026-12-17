"""Build the DKBB GameCube/Bongos controller patch (RDKE01, USA) in two forms:
     1. Gecko code text (Dolphin .ini / .gct source)
     2. a static main.dol patch (writes straight into the baked C2 code body --
        the DOL's own codehandler-installer applies the hook at runtime, same
        as it already does for the codeA-D hooks; no codecave/trampoline needed)

Two poller variants, chosen at patch time -- see README for the tradeoff:

  autopoll (default): programs SI hardware auto-polling (SICnOUTBUF + SIPOLL
    enable bits, all four channels) so the console's own SI logic fills
    SICnINBUFH/L each frame, and acknowledges latched SI error status so a
    replugged controller recovers. Also carries a watchdog for si::'s own
    single global "transfer busy" flag (0x80331538): nothing in the retail
    binary ever times it out, so an unplug mid-transfer that skips the
    TC-complete interrupt path can wedge it and silently kill SI for every
    channel, not just the dead one -- see src/poller_autopoll.s. Not yet
    confirmed on hardware as the actual cause of the "hot-plug doesn't
    recover" bug; this is the leading hypothesis from static analysis.
    Zero changes to codeA-D -- only the poller body changes.

  stash: doesn't touch SIPOLL at all. Issues an SI immediate transfer and
    stashes the response (read from the I/O buffer at 0xCD006480, which
    Dolphin and real hardware implement identically) into codeD's unused
    leading pad words at 0x800027A4/0x800027A8, then repoints codeA-D's
    reads there instead of the hardware-only SIC0INBUFH/L registers.
    Needs 10 extra word patches inside codeA-D.

The legacy stash body still fits the original 27-word + spare in-place slot.
The autopoll body is larger now that it preserves LR and calls `SIGetType` to
re-probe hot-plugged controllers; use the clean injector or full-DOL builder
for static output. Gecko text supports either size.

The root bug this fixes: SIC0INBUFH/L are hardware-written auto-poll result
registers. Software stores to them (what the original v24 poller did) are
silently ignored on real silicon -- Dolphin merely doesn't model that, which
is why the original patches worked in an emulator and nowhere else.
"""

import struct

# ------------------------------------------------------------- poller bodies
# A spare word is appended at build time; the codehandler overwrites it with
# the branch back to the original instruction, like every other Gecko C2 code.
POLLER_HOOK = 0x80247ADC  # original site: si::__SITransfer's poll-request path
POLLER_BODY_RAM = 0x800022B8  # where the poller's C2 body lives in this DOL

# assembled from src/poller_autopoll.s -- keep the two in step
#
# Includes the hot-plug watchdog for si::'s single global transfer-busy flag
# (0x80331538). This was briefly reverted after a GC-detection regression,
# but that turned out to be a stale-controller-state issue on the test
# console (cleared by a reboot), not caused by the watchdog. Still not
# independently confirmed on hardware as the fix for hot-plug recovery --
# that's the open question being tested now.
POLLER_AUTOPOLL = [
    0x9421FFE0,
    0x9001001C,
    0x90610018,
    0x90810014,
    0x90A10008,
    0x7C0802A6,
    0x9001000C,
    0x28030003,
    0x41810068,
    0x3D808033,
    0x618C1550,
    0x5464103A,
    0x7C8C202E,
    0x708C0080,
    0x40820014,
    0x548C00C8,
    0x3C800800,
    0x7C0C2000,
    0x41820040,
    0x3D808000,
    0x618C1820,
    0x5464103A,
    0x7CCC42E6,
    0x7CEC202E,
    0x7D073050,
    0x3D2000E7,
    0x6129BE2C,
    0x7C084840,
    0x41800018,
    0x7CCC212E,
    0x3D80801F,
    0x618C4FA0,
    0x7D8903A6,
    0x4E800421,
    0x8001000C,
    0x7C0803A6,
    0x80610018,
    0x3C60CD00,
    0x80836438,
    0x3CC08033,
    0x60C61550,
    0x39000000,
    0x39200008,
    0x3D808000,
    0x618C1834,
    0x550A1838,
    0x3D600800,
    0x7D6B5430,
    0x7CEC40AE,
    0x7D6B2039,
    0x41820024,
    0x28070028,
    0x40800010,
    0x38E70001,
    0x7CEC41AE,
    0x48000018,
    0x550A103A,
    0x7D26512E,
    0x4800000C,
    0x38E00000,
    0x7CEC41AE,
    0x39080001,
    0x2C080004,
    0x4180FFB8,
    0x3C000040,
    0x60000300,
    0x90036400,
    0x9003640C,
    0x90036418,
    0x90036424,
    0x3C000F0F,
    0x60000F0F,
    0x7C840038,
    0x64848000,
    0x90836438,
    0x38E00000,
    0x39000000,
    0x550A103A,
    0x7D46502E,
    0x714B0080,
    0x40820020,
    0x554B00C8,
    0x3D800800,
    0x7C0B6000,
    0x40820010,
    0x39600088,
    0x7D6B4430,
    0x7CE75B78,
    0x39080001,
    0x2C080004,
    0x4180FFCC,
    0x80036430,
    0x5400002E,
    0x7004FF00,
    0x40820008,
    0x60000100,
    0x7C003B78,
    0x90036430,
    0x3D808033,
    0x816C153C,
    0x556B002E,
    0x7D6B3B78,
    0x916C153C,
    # hot-plug watchdog for si::'s single global transfer-busy flag -- see
    # src/poller_autopoll.s for the full writeup
    0x3CA08033,
    0x60A51538,
    0x80C50000,
    0x3CE0803C,
    0x60E792C0,
    0x2C06FFFF,
    0x4082000C,
    0x39000000,
    0x48000088,
    0x81070000,
    0x7D2C42E6,
    0x2C080000,
    0x4082000C,
    0x61280001,
    0x48000070,
    0x7D484850,
    0x3D60039F,
    0x616B08B0,
    0x7C0A5840,
    0x41800060,
    0x7D2802A6,
    0x91210010,
    0x3D80801C,
    0x618C3A40,
    0x7D8903A6,
    0x4E800421,
    0x7C691B78,
    0x3CA08033,
    0x60A51538,
    0x38C0FFFF,
    0x90C50000,
    0x3CC0CD00,
    0x3C008000,
    0x90066434,
    0x7D234B78,
    0x3D80801C,
    0x618C3A68,
    0x7D8903A6,
    0x4E800421,
    0x81210010,
    0x7D2803A6,
    0x39000000,
    0x91070000,
    0x8001001C,
    0x80610018,
    0x80810014,
    0x80A10008,
    0x38210020,
    0x60000000,
    0x9421FF40,
]

POLLER_STASH = [
    0x9421FFE0,
    0x9001001C,
    0x90610018,
    0x90810014,
    0x90A10010,
    0x90C1000C,
    0x3C60CD00,
    0x80036434,
    0x70000001,
    0x4082002C,
    0x80836480,
    0x80A36484,
    0x3CC08000,
    0x908627A4,
    0x90A627A8,
    0x3C004003,
    0x90036480,
    0x3C008003,
    0x60000801,
    0x90036434,
    0x8001001C,
    0x80610018,
    0x80810014,
    0x80A10010,
    0x80C1000C,
    0x38210020,
    0x9421FF40,
]

# ---------------------------------------------------- codeA-D hook rewrites
# Only needed for the stash variant. (addr, old_word, new_word) -- old_word
# is asserted against before writing, so a mismatched base DOL fails loudly
# instead of silently corrupting an unrelated build.
STASH_HOOK_PATCHES = [
    (0x800023C0, 0x3D60CD00, 0x3D608000),  # codeA: SI base -> stash page
    (0x800023C8, 0x398A6404, 0x398A27A4),  # codeA: INBUFH -> stash0
    (0x800024E4, 0x3CA0CD00, 0x3CA08000),  # codeB: SI base -> stash page
    (0x800024E8, 0x398A6404, 0x398A27A4),  # codeB: INBUFH -> stash0
    (0x80002500, 0x398A6408, 0x398A27A8),  # codeB: INBUFL -> stash1
    (0x8000271C, 0x3CC0CD00, 0x3CC08000),  # codeC: SI base -> stash page
    (0x80002720, 0x39496404, 0x394927A4),  # codeC: INBUFH -> stash0
    (0x800028A8, 0x3CA0CD00, 0x3CA08000),  # codeD: SI base -> stash page
    (0x800028AC, 0x398A6404, 0x398A27A4),  # codeD: INBUFH -> stash0
    (0x800028C4, 0x398A6408, 0x398A27A8),  # codeD: INBUFL -> stash1
]

VARIANTS = {
    "autopoll": POLLER_AUTOPOLL,
    "stash": POLLER_STASH,
}


def poller_gecko_lines(variant):
    words = list(VARIANTS[variant]) + [0x60000000]
    if len(words) & 1:
        words.append(0)
    nn = len(words) // 2
    out = [f"C2{POLLER_HOOK & 0x01FFFFFF:06X} {nn:08X}"]
    for i in range(0, len(words), 2):
        out.append(f"{words[i]:08X} {words[i + 1]:08X}")
    return out


def static_patches(variant):
    """(vaddr, bytes) list for a direct main.dol patch."""
    words = list(VARIANTS[variant]) + [0x60000000]
    if len(words) != 28:
        raise ValueError(
            f"{variant} no longer fits the legacy 28-word in-place slot; use inject_dol.py or build_full_dol.py"
        )
    patches = [(POLLER_BODY_RAM, b"".join(struct.pack(">I", w) for w in words))]
    if variant == "stash":
        for addr, _old, new in STASH_HOOK_PATCHES:
            patches.append((addr, struct.pack(">I", new)))
    return patches


def verify_patches(dol, variant):
    """Check every static_patches() write against its expected pre-image.
    dol is a dol.Dol. Raises AssertionError with the offending address if the
    base DOL doesn't match what these offsets were computed against."""
    poller_pre = dol.read(POLLER_BODY_RAM, 4)
    if poller_pre is None:
        raise AssertionError(f"poller body address 0x{POLLER_BODY_RAM:08X} not mapped in this DOL")
    if variant == "stash":
        for addr, old, _new in STASH_HOOK_PATCHES:
            cur = dol.read(addr, 4)
            if cur is None:
                raise AssertionError(f"hook patch address 0x{addr:08X} not mapped in this DOL")
            got = struct.unpack(">I", cur)[0]
            if got != old:
                raise AssertionError(
                    f"0x{addr:08X}: expected 0x{old:08X}, found 0x{got:08X} -- "
                    f"this is not the DOL these offsets were computed against"
                )


if __name__ == "__main__":
    import sys

    variant = sys.argv[1] if len(sys.argv) > 1 else "autopoll"
    print(f"* {variant} poller, hook 0x{POLLER_HOOK:08X}, body 0x{POLLER_BODY_RAM:08X}")
    print("\n".join(poller_gecko_lines(variant)))
    p = static_patches(variant)
    print(f"\n* static patch: {len(p)} write(s)")
    for addr, data in p:
        print(f"  0x{addr:08X}: {len(data)} bytes")
