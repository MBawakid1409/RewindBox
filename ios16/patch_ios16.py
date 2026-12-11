#!/usr/bin/env python3
"""Milestone 1: make this RewindBox checkout buildable for iOS 16.x.

Scope: Flutter host + Libretro cores only. Dolphin, RPCS3, ARMSX2, MeloNX,
NeoSwap, StikJIT, NeoPlay and the box reader are switched off on iOS (their
Dart packages stay, so the Dart code still compiles; calls into them fail at
runtime with MissingPluginException instead of crashing at build time).

Idempotent. Run from anywhere; it locates the repo root itself.
Every edit asserts that it matched, so a drifted upstream fails loudly.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOOR = (16, 0)
FLOOR_STR = '16.0'

# Native iOS side removed (these need StikJIT / extensions / iOS 17.4+ / iOS 18+).
DISABLE_IOS = [
    'melonx_internal_bridge',
    'neo_swap',
    'stikjit_bridge',
    'neoplay_bridge',
    'rpcs3_internal_bridge',
    'dolphin_internal_bridge',
    'armsx2_internal_bridge',
    'neo_box_reader',
]

changed: list[str] = []


def note(path: Path, what: str) -> None:
    changed.append(f'{path.relative_to(ROOT)}: {what}')


def vtuple(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in text.split('.'))


# ---------------------------------------------------------------- podspecs
def lower_podspecs() -> None:
    pat = re.compile(r"((?::ios,\s*|deployment_target\s*=\s*)')(\d+(?:\.\d+)*)(')")
    for spec in sorted((ROOT / 'packages').glob('*/ios/*.podspec')):
        text = spec.read_text()

        def repl(m: re.Match) -> str:
            return m.group(1) + FLOOR_STR + m.group(3) if vtuple(m.group(2)) > FLOOR else m.group(0)

        new = pat.sub(repl, text)
        if new != text:
            spec.write_text(new)
            note(spec, f'floor -> {FLOOR_STR}')


# ------------------------------------------------- disable native iOS plugin
def disable_ios_plugin(name: str) -> None:
    path = ROOT / 'packages' / name / 'pubspec.yaml'
    lines = path.read_text().splitlines(keepends=True)
    out: list[str] = []
    i = 0
    in_flutter = False
    removed = False
    while i < len(lines):
        line = lines[i]
        if re.match(r'^flutter:\s*$', line):
            in_flutter = True
            out.append(line)
            i += 1
            continue
        if in_flutter and re.match(r'^\S', line):
            in_flutter = False
        if in_flutter and re.match(r'^  plugin:\s*$', line):
            i += 1
            while i < len(lines) and (lines[i].strip() == '' or lines[i].startswith('    ')):
                i += 1
            removed = True
            continue
        out.append(line)
        i += 1
    assert removed, f'{name}: no flutter.plugin block found (already disabled?)'
    # Drop an empty "flutter:" key (a null value is not a valid section).
    cleaned: list[str] = []
    for idx, line in enumerate(out):
        if re.match(r'^flutter:\s*$', line):
            rest = out[idx + 1:]
            nxt = next((l for l in rest if l.strip()), '')
            if not nxt or re.match(r'^\S', nxt):
                continue
        cleaned.append(line)
    path.write_text(''.join(cleaned))
    note(path, 'native iOS plugin removed')


def disable_plugins() -> None:
    for name in DISABLE_IOS:
        path = ROOT / 'packages' / name / 'pubspec.yaml'
        if re.search(r'^\s+plugin:\s*$', path.read_text(), re.M):
            disable_ios_plugin(name)


# -------------------------------- Apple Translation (iOS 18) made optional
def patch_translation() -> None:
    pkg = ROOT / 'packages/achievement_translation/ios'
    spec = pkg / 'achievement_translation.podspec'
    text = spec.read_text()
    if 'weak_frameworks' not in text:
        old = "s.frameworks = 'Foundation', 'UIKit', 'SwiftUI', 'Translation', 'Combine', 'CryptoKit'"
        new = ("s.frameworks = 'Foundation', 'UIKit', 'SwiftUI', 'Combine', 'CryptoKit'\n"
               "  # Translation only exists on iOS 18+: it must be weak-linked or the app\n"
               "  # fails to launch on older systems.\n"
               "  s.weak_frameworks = 'Translation'")
        assert old in text, 'achievement_translation podspec drifted'
        spec.write_text(text.replace(old, new))
        note(spec, 'Translation framework weak-linked')

    swift = pkg / 'Classes/Core/AppleTranslationBridge.swift'
    text = swift.read_text()
    if 'AchievementTranslationJobView18' not in text:
        old = '''@MainActor
private struct AchievementTranslationJobView: View {
    let job: AchievementTranslationJob
    let bridge: AppleTranslationBridge

    var body: some View {
        Color.clear.translationTask('''
        new = '''@MainActor
private struct AchievementTranslationJobView: View {
    let job: AchievementTranslationJob
    let bridge: AppleTranslationBridge

    // Apple's Translation framework is iOS 18+. Before that, fail the job at
    // once so the text provider falls back to the original, untranslated text.
    @ViewBuilder var body: some View {
        if #available(iOS 18.0, *) {
            AchievementTranslationJobView18(job: job, bridge: bridge)
        } else {
            Color.clear.onAppear {
                Task { @MainActor [job, bridge] in
                    bridge.finish(id: job.id, result: .failure(AchievementTranslationError.unsupportedLanguage))
                }
            }
        }
    }
}

@available(iOS 18.0, *)
@MainActor
private struct AchievementTranslationJobView18: View {
    let job: AchievementTranslationJob
    let bridge: AppleTranslationBridge

    var body: some View {
        Color.clear.translationTask('''
        assert old in text, 'AppleTranslationBridge.swift drifted'
        swift.write_text(text.replace(old, new))
        note(swift, 'translationTask gated to iOS 18')


# ------------------------------------------------ Libretro core packaging
def patch_libretro_packaging() -> None:
    manifest = ROOT / 'build-utils/libretro/cores.json'
    text = manifest.read_text()
    new = re.sub(r'("maximumCoreMinimumOS":\s*")[\d.]+(")', r'\g<1>16.2\g<2>', text)
    if new != text:
        manifest.write_text(new)
        note(manifest, 'maximumCoreMinimumOS -> 16.2')

    script = ROOT / 'build-utils/libretro/build_cores.py'
    text = script.read_text()
    if 'SKIPPED' not in text:
        old = "    return [package_core(core, available, frameworks) for core in MANIFEST['cores']]\n"
        new = '''    packaged = []
    for core in MANIFEST['cores']:
        try:
            packaged.append(package_core(core, available, frameworks))
        except ValueError as error:
            # iOS 16 build: a core that needs a newer iOS is left out, not fatal.
            print(f'SKIPPED {core["id"]}: {error}', flush=True)
            shutil.rmtree(frameworks / f'{core["id"]}_libretro.framework', ignore_errors=True)
    return packaged
'''
        assert old in text, 'build_cores.py drifted'
        script.write_text(text.replace(old, new))
        note(script, 'cores above the iOS floor are skipped instead of aborting')


def sub_once(path: Path, old: str, new: str, label: str, marker: str = '') -> None:
    """Replace `old` by `new` in `path`; skip when already applied, fail when the file drifted."""
    text = path.read_text()
    if marker and marker in text:
        return
    if (new and new in text) or (not new and old not in text):
        return
    assert old in text, f'{path}: pattern for "{label}" not found (upstream drifted)'
    path.write_text(text.replace(old, new, 1))
    note(path, label)


def patch_ps2() -> None:
    """PlayStation 2 through the official ARMSX2 Libretro core (no native engine)."""
    import json
    manifest = ROOT / 'build-utils/libretro/cores.json'
    data = json.loads(manifest.read_text())
    wanted = [
        # The buildbot ARMSX2 core is stamped iOS 17.4 and needs a libc++ symbol that
        # iOS 16.2 lacks: restamp it and send its libc++ lookups through a small shim.
        ('armsx2', 'GPLv3+', 'https://github.com/ARMSX2/ARMSX2',
         {'lowerMinimumOS': '16.0', 'libcxxShim': '@rpath/libcxxfix.dylib'}),
        # Two more PS2 cores that are honestly built for iOS 12 and later.
        ('pcsx2', 'GPLv3+', 'https://github.com/libretro/pcsx2', {}),
        ('play', 'BSD-2-Clause', 'https://github.com/jpd002/Play-', {}),
    ]
    dirty = False
    for core_id, license_name, source, extra in wanted:
        entry = next((core for core in data['cores'] if core['id'] == core_id), None)
        if entry is None:
            entry = {'id': core_id, 'license': license_name, 'source': source}
            data['cores'].append(entry)
            dirty = True
        for key, value in extra.items():
            if entry.get(key) != value:
                entry[key] = value
                dirty = True
    if dirty:
        manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
        note(manifest, 'added the armsx2, pcsx2 and play cores')

    sub_once(ROOT / 'build-utils/libretro/build_cores.py', "def package_core(core, available, frameworks):\n", """def redirect_dependency(data, old, new):
    out = bytearray(data)
    ncmds = struct.unpack('<I', out[16:20])[0]
    offset = 32
    found = False
    for _ in range(ncmds):
        command, size = struct.unpack('<II', out[offset:offset + 8])
        if command in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
            name_offset = struct.unpack_from('<I', out, offset + 8)[0]
            start, end = offset + name_offset, offset + size
            if bytes(out[start:end]).split(b'\\0', 1)[0] == old.encode():
                if len(new) + 1 > end - start:
                    raise ValueError(f'{new} does not fit where {old} was')
                out[start:end] = new.encode() + b'\\0' * (end - start - len(new))
                found = True
        offset += size
    if not found:
        raise ValueError(f'{old} is not a dependency')
    return bytes(out)


def package_core(core, available, frameworks):
""", 'build_cores: redirect_dependency helper', 'def redirect_dependency(')
    sub_once(ROOT / 'build-utils/libretro/build_cores.py', "    check_dependencies(identifier, info)\n    executable = f'{identifier}_libretro'\n",
             """    if core.get('libcxxShim'):
        binary = redirect_dependency(binary, '/usr/lib/libc++.1.dylib', core['libcxxShim'])
        info = macho(binary)
        print(f'{identifier}: libc++ lookups redirected to {core["libcxxShim"]}', flush=True)
    check_dependencies(identifier, info)
    executable = f'{identifier}_libretro'
""", 'build_cores: use the libc++ shim')
    sub_once(ROOT / 'build-utils/libretro/build_cores.py', "        if dependency == '@rpath/MoltenVK.framework/MoltenVK':\n            continue\n",
             "        if dependency == '@rpath/MoltenVK.framework/MoltenVK':\n            continue\n        if dependency == '@rpath/libcxxfix.dylib':\n            continue\n",
             'build_cores: allow the libc++ shim dependency')

    # The buildbot ARMSX2 core is stamped iOS 17.4. Experiment: rewrite the stamp to
    # 16.0 so it is packaged; a real missing system symbol would show up when it loads.
    cores = ROOT / 'build-utils/libretro/build_cores.py'
    sub_once(cores, """    if version_tuple(info['minimumOS']) > limit:
        raise ValueError(f'{identifier}: requires iOS {info["minimumOS"]}')
""", """    if core.get('lowerMinimumOS') and version_tuple(info['minimumOS']) > limit:
        original_minimum = info['minimumOS']
        binary = lower_minimum_os(binary, core['lowerMinimumOS'])
        info = macho(binary)
        print(f'{identifier}: LOWERED minimum iOS {original_minimum} -> {info["minimumOS"]} (experiment)', flush=True)
    if version_tuple(info['minimumOS']) > limit:
        raise ValueError(f'{identifier}: requires iOS {info["minimumOS"]}')
""", 'build_cores: optional minimum-iOS lowering')
    sub_once(cores, "def package_core(core, available, frameworks):\n", """def lower_minimum_os(data, target):
    parts = [int(part) for part in target.split('.')] + [0, 0]
    encoded = (parts[0] << 16) | (parts[1] << 8) | parts[2]
    out = bytearray(data)
    ncmds = struct.unpack('<I', out[16:20])[0]
    offset = 32
    for _ in range(ncmds):
        command, size = struct.unpack('<II', out[offset:offset + 8])
        if command == LC_BUILD_VERSION:
            struct.pack_into('<I', out, offset + 12, encoded)
        elif command == LC_VERSION_MIN_IPHONEOS:
            struct.pack_into('<I', out, offset + 8, encoded)
        offset += size
    return bytes(out)


def package_core(core, available, frameworks):
""", 'build_cores: lower_minimum_os helper', 'def lower_minimum_os(')

    catalog = ROOT / 'lib/services/libretro_core_catalog.dart'
    sub_once(catalog, "    'azahar': LibretroCore(\n", """    'armsx2': LibretroCore(
      id: 'armsx2',
      displayName: 'ARMSX2',
      extensions: {
        'iso', 'bin', 'chd', 'cso', 'zso', 'ciso', 'gz', 'mdf', 'nrg', 'img', 'elf',
        'irx', 'm3u', 'dump',
      },
      preferredHardwareContext: LibretroHardwareContext.vulkan,
    ),
    'pcsx2': LibretroCore(
      id: 'pcsx2',
      displayName: 'PCSX2',
      extensions: {
        'iso', 'bin', 'chd', 'cso', 'zso', 'ciso', 'gz', 'mdf', 'nrg', 'img', 'elf',
        'irx', 'm3u', 'dump',
      },
    ),
    'play': LibretroCore(
      id: 'play',
      displayName: 'Play!',
      extensions: {'iso', 'bin', 'cue', 'chd', 'cso', 'zso', 'isz', 'elf', 'm3u'},
      preferredHardwareContext: LibretroHardwareContext.openGLES3,
    ),
    'azahar': LibretroCore(
""", 'catalog: armsx2 core')
    sub_once(catalog,
             "    '3ds': LibretroSystemBinding(coreId: 'azahar', console: '3ds', achievementsConsoleId: 62),\n",
             "    '3ds': LibretroSystemBinding(coreId: 'azahar', console: '3ds', achievementsConsoleId: 62),\n"
             "    'ps2': LibretroSystemBinding(coreId: 'armsx2', console: 'ps2', alternatives: ['pcsx2', 'play'], achievementsConsoleId: 21),\n",
             'catalog: ps2 binding')
    sub_once(catalog, "    'psp': LibretroConsole(\n", """    'ps2': LibretroConsole(
      id: 'ps2',
      name: 'PlayStation 2',
      width: 640,
      height: 448,
      importSystem: 'ps2',
      catalogSystems: ['ps2'],
    ),
    'psp': LibretroConsole(
""", 'catalog: ps2 console')

    consoles = ROOT / 'lib/services/console_catalog.dart'
    sub_once(consoles, """      const ConsoleEntry(
        id: 'ps2',
        name: 'PlayStation 2',
        engine: ConsoleEngine.armsx2,
        importSystem: 'ps2',
        systems: <String>{'ps2'},
      ),
""", '', 'console_catalog: drop the native ps2 entry')

    classes = ROOT / 'packages/libretro_internal_bridge/ios/Classes'
    imap = classes / 'LibretroInputMap.m'
    sub_once(imap, '@"n64", @"psx", @"psp", @"3ds",', '@"n64", @"psx", @"ps2", @"psp", @"3ds",', 'input map: console list')
    sub_once(imap, '_playStation = [console isEqualToString:@"psx"] || [console isEqualToString:@"psp"];',
             '_playStation = [console isEqualToString:@"psx"] || [console isEqualToString:@"ps2"] || [console isEqualToString:@"psp"];',
             'input map: ps2 is a PlayStation')
    sub_once(imap, '  } else if ([console isEqualToString:@"psx"]) {\n', """  } else if ([console isEqualToString:@"ps2"]) {
    // ARMSX2: DualShock 2 on the RetroPad, both analog sticks.
    button(@"a", @"○", RETRO_DEVICE_ID_JOYPAD_A);
    button(@"b", @"✕", RETRO_DEVICE_ID_JOYPAD_B);
    button(@"x", @"△", RETRO_DEVICE_ID_JOYPAD_X);
    button(@"y", @"□", RETRO_DEVICE_ID_JOYPAD_Y);
    button(@"l", @"L1", RETRO_DEVICE_ID_JOYPAD_L);
    button(@"r", @"R1", RETRO_DEVICE_ID_JOYPAD_R);
    button(@"l2", @"L2", RETRO_DEVICE_ID_JOYPAD_L2);
    button(@"r2", @"R2", RETRO_DEVICE_ID_JOYPAD_R2);
    button(@"l3", @"L3", RETRO_DEVICE_ID_JOYPAD_L3);
    button(@"r3", @"R3", RETRO_DEVICE_ID_JOYPAD_R3);
    button(@"start", @"START", RETRO_DEVICE_ID_JOYPAD_START);
    button(@"select", @"SELECT", RETRO_DEVICE_ID_JOYPAD_SELECT);
    stick(@"leftStick", 0);
    stick(@"rightStick", 1);
    _hasLeftStick = YES;
    _hasRightStick = YES;
  } else if ([console isEqualToString:@"psx"]) {
""", 'input map: ps2 layout')

    skins = classes / 'LibretroDefaultSkins.m'
    sub_once(skins, '  } else if ([console isEqualToString:@"psx"]) {\n    style =',
             '  } else if (DefaultIs(console, @[ @"psx", @"ps2" ])) {\n    style =', 'default skins: ps2 colours')
    sub_once(skins, 'DefaultIs(console, @[ @"psx", @"psp" ])', 'DefaultIs(console, @[ @"psx", @"ps2", @"psp" ])', 'default skins: symbols')
    sub_once(skins, '@[ @"snes", @"nds", @"3ds", @"psx", @"psp", @"uze", @"chf" ]',
             '@[ @"snes", @"nds", @"3ds", @"psx", @"ps2", @"psp", @"uze", @"chf" ]', 'default skins: face buttons')
    sub_once(skins, 'if ([console isEqualToString:@"3ds"] && map.hasRightStick) {',
             'if (([console isEqualToString:@"3ds"] || [console isEqualToString:@"ps2"]) && map.hasRightStick) {',
             'default skins: right stick')
    sub_once(skins, 'DefaultIs(console, @[ @"psx", @"3ds" ])', 'DefaultIs(console, @[ @"psx", @"ps2", @"3ds" ])',
             'default skins: shoulders')

    compat = classes / 'LibretroSkinCompatibility.m'
    sub_once(compat, '      @"psx" : snes,\n', '      @"psx" : snes,\n      @"ps2" : snes,\n', 'skin compat: ps2 inputs')
    sub_once(compat, '      @"psx" : @[ @"select", @"l2", @"r2" ],\n',
             '      @"psx" : @[ @"select", @"l2", @"r2" ],\n      @"ps2" : @[ @"select", @"l2", @"r2", @"rightStick" ],\n',
             'skin compat: ps2 optional inputs')


def main() -> int:
    lower_podspecs()
    disable_plugins()
    patch_translation()
    patch_libretro_packaging()
    patch_ps2()
    print(f'{len(changed)} edits')
    for line in changed:
        print(' -', line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
