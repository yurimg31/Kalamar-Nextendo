"""The Splatoon 3 targets agree with what the runtime knows of them, without game files.

    python tests/splat3_targets_check.py

For every Splatoon 3 target of recomp/targets.py: runtime/splat3_addr.c has its row (and no row names an unknown
target), with a RomFS tag and every offset the start scene and the automatic match read without a fallback; its patch
table parses (recomp/patches.py); each call of a host function a site's replacement makes lands on one 4 KiB patch page,
at an offset the runtime registers a host function for (RT_PATCH_PAGE + x in runtime/*.c); a table with the
mouse_native or input_first set has the row's offsets those sets' host functions use; and the targets that share a
patch set have it with the same switch, the same number of sites and the same original words, site by site.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'recomp'))

import patches  # noqa: E402
import targets  # noqa: E402

# What automatch_init (runtime/auto_match.c) and scene_start_init (runtime/scene_start.c) refuse to run without.
REQUIRED = ('boot_choice', 'request_scene', 'boot_plaza_call', 'boot_playermake_call', 'scene_states',
            'pia_browse_done', 'net_browse', 'save_holder', 'room_commit', 'room_screen', 'net_versus_out',
            'net_versus_in', 'net_common_out', 'net_common_in', 'net_common_in_b', 'rule_names', 'plaza_state',
            'lobby_state', 'lobby_abandoned', 'save_rule', 'rec_my_index', 'person_size', 'person_result',
            'person_index')
# The row's offsets a patch set's host functions use (runtime/mouse_native.c setup, runtime/input_first.c gyro_entry)
BY_SET = {'mouse_native': ('gyro_tuning', 'gyro_attitude_load', 'pitch_curve', 'camera_pose'),
          'input_first': ('gyro_processor',)}


def rows():
    text = (ROOT / 'runtime' / 'splat3_addr.c').read_text(encoding='utf-8')
    body = text[text.index('rows[] = {'):text.index('};', text.index('rows[] = {'))]
    out = {}
    for row in re.findall(r'\{(\.target = .*?)\}', body, re.S):
        fields = dict(re.findall(r'\.([a-z_0-9]+) = ("[^"]*"|-?(?:0x)?[0-9a-f]+)', row))
        out[fields.pop('target').strip('"')] = fields
    return out


def host_offsets():
    found = set()
    for path in (ROOT / 'runtime').glob('*.c'):
        found |= {int(x, 16) for x in re.findall(r'RT_PATCH_PAGE \+ (0x[0-9a-f]+)', path.read_text(encoding='utf-8',
                                                                                                    errors='replace'))}
    return found


def bl_target(word, at):
    imm = word & 0x3FFFFFF
    if imm & 0x2000000:
        imm -= 0x4000000
    return at + 4 * imm


def main():
    problems = []
    have = rows()
    hosts = host_offsets()
    names = sorted(targets.SPLATOON3)
    for name in sorted(set(have) - set(names)):
        problems.append(f'runtime/splat3_addr.c: a row for {name}, which recomp/targets.py does not know')
    sets_by_target = {}
    for name in names:
        t = targets.get(name)
        row = have.get(name)
        if row is None:
            problems.append(f'{name}: no row in runtime/splat3_addr.c')
            row = {}
        if not row.get('romfs_tag', '""').strip('"'):
            problems.append(f'{name}: no RomFS tag')
        for f in REQUIRED:
            if int(row.get(f, '0'), 0) == 0:
                problems.append(f'{name}: the row has no {f}')
        if not t.patches:
            problems.append(f'{name}: no patch table')
            continue
        path = ROOT / t.patches
        mods = [('main', 0x7000000000, 0x8000000), ('sdk', 0x7010000000, 0x1000000)]   # a layout with room for the page
        try:
            table = patches.load(path, mods)
        except patches.PatchError as e:
            problems.append(f'{name}: {e}')
            continue
        set_names = [s[0] for s in table.sets]
        sets_by_target[name] = (table, path)
        for s, fields in BY_SET.items():
            if s in set_names:
                for f in fields:
                    if int(row.get(f, '0'), 0) == 0:
                        problems.append(f'{name}: its table has the {s} set, its row no {f}')
        pages = set()
        for off, alts in table.sites.get('main', {}).items():
            for k, repl, orig in alts:
                for w in repl:
                    if isinstance(w, int) and w & 0xFC000000 == 0x94000000 and w != orig:
                        to = bl_target(w, off)
                        pages.add(to & ~0xFFF)
                        if to & 0xFFF not in hosts:
                            problems.append(f'{name}: {set_names[k]} main+{off:#x} calls page offset {to & 0xFFF:#x}, '
                                            f'where no host function is registered')
        if len(pages) > 1:
            problems.append(f'{name}: the host calls of its sites reach {len(pages)} pages: '
                            + ', '.join(f'main+{p:#x}' for p in sorted(pages)))
    # targets sharing a patch set
    shared = {}
    for name, (table, _) in sets_by_target.items():
        for i, (s, env, default) in enumerate(table.sets):
            # in file order (the table keeps the sites in the order of their lines)
            origs = [o for off, alts in table.sites.get('main', {}).items() for k, _, o in alts if k == i]
            shared.setdefault(s, []).append((name, env, default, origs))
    for s, uses in shared.items():
        first = uses[0]
        for other in uses[1:]:
            if other[1:3] != first[1:3]:
                problems.append(f'set {s}: {first[0]} has {first[1]} {first[2]}, {other[0]} {other[1]} {other[2]}')
            if len(other[3]) != len(first[3]):
                problems.append(f'set {s}: {len(first[3])} sites in {first[0]}, {len(other[3])} in {other[0]}')
            elif other[3] != first[3]:
                problems.append(f'set {s}: the original words of {first[0]} and {other[0]} differ, site by site')
    for p in problems:
        print(p)
    print(f'splat3_targets_check: {len(names)} targets, {len(have)} rows, {len(hosts)} host offsets, '
          f'{len(shared)} patch sets, {len(problems)} problems')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
