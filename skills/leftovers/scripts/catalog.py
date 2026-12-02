"""The catalog of known, regenerable disk users. Ported from the Leftovers app's
`Disk/CleanupTarget.swift` (17 developer caches) and extended.

Each entry's `paths` are relative to the home folder. They are also the
ONLY folders clean.py may empty by hand (the allowlist), and only when
`rm_ok` is true; otherwise it must use the entry's own `clean` command.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from common import HOME, REVIEW, SAFE

XCODE = ("Xcode", "xcodebuild", "swift-build", "swift-frontend", "SourceKitService")


@dataclass(frozen=True)
class Entry:
    id: str
    label: str
    paths: Tuple[str, ...]
    clean: Optional[Tuple[str, ...]] = None   # the tool's own command; preferred
    rm_ok: bool = True                         # may empty `paths` by hand
    group: str = SAFE                          # SAFE: rebuilds itself. REVIEW: costly or not regenerable
    regenerable: bool = True
    risk: str = "Downloads again the next time it's needed."
    running: Tuple[str, ...] = ()              # process names that block cleaning
    patterns: Tuple[str, ...] = ()             # argv substrings that block cleaning
    report_only: bool = False                  # listed, never cleaned by script
    tags: Tuple[str, ...] = field(default=())

    def abs_paths(self, home: Optional[Path] = None) -> List[str]:
        base = home or HOME
        return [str(base / p) for p in self.paths]


CATALOG: List[Entry] = [
    # JavaScript
    Entry("npm", "npm cache", (".npm/_cacache",), ("npm", "cache", "clean", "--force"),
          running=("npm", "npx"), patterns=("npm-cli.js", "npx-cli.js")),
    Entry("pnpm", "pnpm store (unreferenced packages)", ("Library/pnpm/store",), ("pnpm", "store", "prune"),
          rm_ok=False, running=("pnpm",), patterns=("pnpm.cjs",),
          risk="Only packages no project links to are removed."),
    Entry("yarn", "Yarn cache", ("Library/Caches/Yarn", ".yarn/berry/cache"),
          running=("yarn",), patterns=("yarn.js", "yarn.cjs")),
    Entry("bun", "Bun install cache", (".bun/install/cache",), ("bun", "pm", "cache", "rm"), running=("bun",)),
    Entry("node-gyp", "node-gyp headers", ("Library/Caches/node-gyp",), running=("node-gyp",)),
    # Python
    Entry("pip", "pip cache", ("Library/Caches/pip",), ("python3", "-m", "pip", "cache", "purge"),
          running=("pip", "pip3"), patterns=("-m pip",)),
    Entry("uv", "uv cache", (".cache/uv",), ("uv", "cache", "clean"), running=("uv", "uvx")),
    Entry("poetry", "Poetry download cache (cache/ + artifacts/ only)",
          ("Library/Caches/pypoetry/cache", "Library/Caches/pypoetry/artifacts"),
          running=("poetry",), patterns=("bin/poetry",),
          risk="Never touches pypoetry/virtualenvs (the project venvs)."),
    # Go, Rust, JVM
    Entry("go-build", "Go build cache", ("Library/Caches/go-build",), ("go", "clean", "-cache"), running=("go",),
          risk="The next Go build compiles from scratch."),
    Entry("go-mod", "Go module cache", ("go/pkg/mod",), ("go", "clean", "-modcache"), rm_ok=False,
          running=("go", "gopls"), risk="Modules download again; files are read-only, so only `go clean` can remove them."),
    Entry("cargo", "Cargo registry and git downloads", (".cargo/registry/cache", ".cargo/registry/src", ".cargo/git"),
          running=("cargo", "rustc", "rust-analyzer")),
    Entry("gradle", "Gradle caches", (".gradle/caches",), running=("gradle",), patterns=("GradleDaemon", "GradleWrapperMain")),
    # Apple
    Entry("cocoapods", "CocoaPods cache", ("Library/Caches/CocoaPods",), ("pod", "cache", "clean", "--all"),
          running=("pod",)),
    Entry("swiftpm", "Swift package cache", ("Library/Caches/org.swift.swiftpm",), running=XCODE),
    Entry("xcode-derived-data", "Xcode build files (DerivedData)", ("Library/Developer/Xcode/DerivedData",),
          running=XCODE, risk="The next Xcode build starts from scratch."),
    Entry("xcode-device-support", "Xcode device support", tuple(
        f"Library/Developer/Xcode/{os_} DeviceSupport" for os_ in ("iOS", "watchOS", "tvOS", "visionOS")),
          running=("Xcode",), risk="Rebuilt when you plug in a device again."),
    Entry("simulator-caches", "Simulator caches", ("Library/Developer/CoreSimulator/Caches",),
          running=("Simulator", "launchd_sim")),
    Entry("xcode-archives", "Xcode archives", ("Library/Developer/Xcode/Archives",), group=REVIEW, regenerable=False,
          running=("Xcode",), risk="Not regenerable: holds shipped builds and their dSYMs (needed to read crash logs)."),
    Entry("homebrew", "Homebrew downloads and old versions", ("Library/Caches/Homebrew",), ("brew", "cleanup", "-s"),
          running=("brew",), patterns=("Homebrew/Library/Homebrew/brew.rb",),
          risk="Old downloads and outdated formula versions go; installed tools stay."),
    # Browsers for tests, AI models
    Entry("playwright", "Playwright browsers", ("Library/Caches/ms-playwright",), patterns=("playwright",),
          risk="Browsers download again on the next test run."),
    Entry("puppeteer", "Puppeteer browsers", (".cache/puppeteer",), patterns=("puppeteer",)),
    Entry("huggingface", "Hugging Face models", (".cache/huggingface/hub",), group=REVIEW,
          patterns=("huggingface", "transformers"), risk="Models download again, often many GB each."),
    Entry("ollama", "Ollama models", (".ollama/models",), report_only=True, running=("ollama",),
          risk="Blobs are shared between models: remove one with `ollama rm <model>`."),
    Entry("lm-studio", "LM Studio models", (".lmstudio/models", ".cache/lm-studio/models"), report_only=True,
          running=("LM Studio",), risk="Remove models from inside LM Studio."),
    # Yours
    Entry("trash", "Trash", (".Trash",), group=REVIEW, regenerable=False,
          risk="Permanently deletes what is in the Trash."),
]

BY_ID: Dict[str, Entry] = {e.id: e for e in CATALOG}


def allowlisted(path: str, home: Optional[Path] = None) -> bool:
    """True only for a path that is exactly one of the catalog's rm-able paths."""
    return any(path == p for e in CATALOG if e.rm_ok and not e.report_only for p in e.abs_paths(home))
