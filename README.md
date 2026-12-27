# PHX

Create, partition, format, and manipulate disk images in userspace without root.

PHX (Phoenix) is a single CLI tool for Linux, macOS, and Windows.

> Status: PHX is currently in early development (`0.x`). CLI flags and behavior may still change.

## Quickstart

Create a 64 MB GPT disk image, add an EFI-System-Partition, format it as FAT16, and copy a bootloader into it:

```sh
# 1. Create a raw disk image
phx disk create disk.img raw 64M

# 2. Create a GPT partition table
phx partition create disk.img gpt

# 3. Add a 62 MB bootable partition starting at 1 MB
phx partition add disk.img 1 1M 62M --type esp

# 4. Format first partition as FAT (chooses FAT16 because of the partition size)
phx filesystem format disk.img@:1 fat

# 5. Create directories and insert the bootloader file
phx filesystem mkdir disk.img@:1 /EFI
phx filesystem mkdir disk.img@:1 /EFI/BOOT
phx filesystem insert disk.img@:1 /EFI/BOOT/BOOTX64.EFI ./bootx64.efi

# 6. Inspect the directory tree
phx filesystem tree disk.img@:1 /
```

## Installation

### Homebrew (macOS/Linux)

PHX is distributed via a custom Homebrew tap (third-party formula repository). You may use the full path to avoid potential future conflicts with other taps or Homebrew Core. As of the time of writing this README, there are no known conflicts with Homebrew Core. As of Homebrew 6.0.0, third-party taps must be explicitly trusted before their formulae can be loaded.

```sh
# Load the tap
brew tap JonathanMohr/tap

# Homebrew 6+:
brew trust JonathanMohr/tap # trust the whole tap
# or
brew trust --formula JonathanMohr/tap/phx # Only trust the formula

# Install PHX
brew install JonathanMohr/tap/phx
# or (if there are no conflicts)
brew install phx
```

### Scoop (Windows)

PHX is distributed via a custom Scoop bucket (third-party repository). You may use the full name to avoid potential future conflicts with other buckets or Scoop named buckets. As of the time of writing this README, there are no known conflicts with Scoop Core.

```sh
# Load the Scoop bucket (You can choose a different name)
scoop bucket add JonathanMohr https://github.com/JonathanMohr/scoop-bucket

# Install PHX
scoop install JonathanMohr/phx # Use the name you chose
# or (if there are no conflicts)
scoop install phx
```

### Prebuilt Archives (Linux, macOS, Windows)

Prebuilt release archives for Linux x86-64, Linux arm64, macOS arm64, Windows x86-64, and Windows arm64 are available on the [GitHub Releases](https://github.com/JonathanMohr/PHX/releases) page.

Each archive contains a ready-to-use install prefix (`bin/`, `share/`, `docs/`, `LICENSES/`, etc.). Extract it to a directory of your choice (e.g. `~/.local/phx`) and add its `bin/` folder to your `PATH`.

### Build from source

If you decide to build manually, you will need the following tools available in your PATH:

- Python 3.11+
- clang, clang++
- lld, llvm-ar
- llvm-dsymutil or dsymutil (only required when targeting macOS)

```sh
# Clone and enter the repository
git clone https://github.com/JonathanMohr/PHX
cd phx

# Build (-t none = do not run tests)
python3 -m build [-t none]
# or
python -m build [-t none]
```

After building, `./dist` will contain the install prefix (`/bin`, etc.). Copy its contents to a location of your choice (e.g. `~/.local/phx`), then either add its directories to your `PATH` (and possibly `MANPATH`, etc.), or link the necessary files and directories into a directory that's already on it.

## Third-Party

This distribution bundles the following third-party components:

- [utf8proc](https://github.com/JuliaStrings/utf8proc) (MIT, Unicode-DFS-2016), see `third_party/utf8proc/`

License texts are in `LICENSES/`.

## License

This project is licensed under Apache-2.0.
Files in `embed/` are additionally licensed under 0BSD.
