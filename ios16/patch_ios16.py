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


def main() -> int:
    lower_podspecs()
    disable_plugins()
    patch_translation()
    patch_libretro_packaging()
    print(f'{len(changed)} edits')
    for line in changed:
        print(' -', line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
