from build.defs import OS, ARCH, OPTIMIZATION, PORTABILITY, LINKING, HOST, BuildContext, BuildMode, TESTCLASS, ThirdPartyLibrary

from build.toolchain.toolchain import Toolchain
from build.toolchain.get import Get_LLVM_Toolchain

from build.compileCommands import CompileCommands
import build.cache as cacheModule
import build.buildlogger as buildlogger
import build.archive as archiveModule

from build.toolchain.nasm import Compile_Assembly_To_Binary

from build.test import test

from pathlib import Path
import sys
import argparse
import logging
import copy
import shutil
import platform
import subprocess
import os

def Build_Sources_To_Objects(logger: logging.Logger, toolchain: Toolchain, mode: BuildMode, src_dir: Path, build_dir: Path, doCompileCommands: bool) -> list[Path]:
    patterns = ["*.c", "*.cpp", "*.asm"]

    files: list[Path] = []
    for pattern in patterns:
        files.extend(src_dir.rglob(pattern))

    objects: list[Path] = []
    for file in files:
        try:
            if file.suffix == ".c":
                object = toolchain.Compile_C_Source(mode, file, file.relative_to(src_dir), build_dir, doCompileCommands)
            elif file.suffix == ".cpp":
                object = toolchain.Compile_CPP_Source(mode, file, file.relative_to(src_dir), build_dir, doCompileCommands)
            elif file.suffix == ".asm":
                object = toolchain.Compile_Assembly_Source(mode, file, file.relative_to(src_dir), build_dir, doCompileCommands)
            else:
                logger.warning(f"Invalid source extension of file {file}")
                continue

        except Exception as e:
            logger.error(f"Compilation of {file} failed: {e}")
            raise e
        
        objects.append(object)

    return objects

def Build_Static_Library(logger: logging.Logger, toolchain: Toolchain, mode: BuildMode, src_dir: Path, extra_objects: list[Path], build_dir: Path, name: str, doCompileCommands: bool) -> Path:
    objects = Build_Sources_To_Objects(logger, toolchain, mode, src_dir, build_dir, doCompileCommands)
    
    try:
        lib = toolchain.Archive_Objects(mode, [*extra_objects, *objects], name, build_dir)

    except Exception as e:
        logger.error(f"Archiving static library {name} failed: {e}")
        raise e
    
    return lib

def Build_Dynamic_Library(logger: logging.Logger, toolchain: Toolchain, mode: BuildMode, libraries: list[Path], src_dir: Path, build_dir: Path, name: str, doCompileCommands: bool, plugin: bool = False) -> tuple[Path, Path | None, Path | None]:
    objects = Build_Sources_To_Objects(logger, toolchain, mode, src_dir, build_dir, doCompileCommands)
    
    try:
        dylib, implib, debug_info = toolchain.Link_DynamicLibrary(mode, objects, libraries, name, build_dir, plugin)

    except Exception as e:
        logger.error(f"Linking dynamic library {name} failed: {e}")
        raise e
    
    return dylib, implib, debug_info


def Build_Executable(logger: logging.Logger, toolchain: Toolchain, mode: BuildMode, static_libs: list[Path], libraries: list[tuple[list[tuple[Path, Path | None, Path | None]], list[Path]]], src_dir: Path, build_dir: Path, name: str) -> tuple[Path, Path | None]:
    objects = Build_Sources_To_Objects(logger, toolchain, mode, src_dir, build_dir, True)
    
    libs: list[Path] = []

    for static_lib in static_libs:
        libs.append(static_lib)

    for library in libraries:
        dynamic_libraries, static_libraries = library

        if mode.linking == LINKING.DYNAMIC:
            for dynamic_library in dynamic_libraries:
                dylib, implib, _debug_info = dynamic_library
                if implib: libs.append(implib)
                else: libs.append(dylib)
        else:
            for static_library in static_libraries:
                libs.append(static_library)

    try:
        executable, executable_debug_info = toolchain.Link_Executable(mode, objects, libs, name, build_dir)

    except Exception as e:
        logger.error(f"Linking executable {name} failed: {e}")
        raise e
    
    return executable, executable_debug_info


def Copy_Path(logger: logging.Logger, src: Path, dst: Path):
    if src.exists():
        if dst.exists():
            if dst.is_file(): dst.unlink()
            elif dst.is_dir(): shutil.rmtree(str(dst))

        if src.is_file():
            shutil.copy2(str(src), str(dst))
        elif src.is_dir():
            shutil.copytree(str(src), str(dst))
    else:
        logger.warning(f"{src} does not exist")

def run_git(cmd: list[str]):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode().strip()
    except subprocess.CalledProcessError:
        return None

def get_version() -> str:
    commit_hash = run_git(["git", "rev-parse", "--short", "HEAD"])
    if not commit_hash:
        commit_hash = "unknown"

    last_tag = run_git(["git", "describe", "--tags", "--abbrev=0"])
    
    if last_tag:
        commits_since_tag = run_git(["git", "rev-list", f"{last_tag}..HEAD", "--count"])
        if commits_since_tag and commits_since_tag != "0":
            version = f"{last_tag}-dev.{commits_since_tag}+{commit_hash}"
        else:
            version = f"{last_tag}+{commit_hash}"
    else:
        branch = run_git(["git", "rev-parse", "--abbrev-ref", "HEAD"]) or "unknown-branch"
        version = f"{branch}+{commit_hash}"
    
    return version


def to_c_identifier(name: str) -> str:
    ident = "".join(c if c.isalnum() else "_" for c in name)
    if ident[0].isdigit():
        ident = "_" + ident
    return ident

def generate_header(input_path: str, output_path: str, var_name: str | None = None, bytes_per_line: int = 16):
    with open(input_path, "rb") as f:
        data = f.read()

    if var_name is None:
        base = os.path.basename(input_path)
        var_name = to_c_identifier(base)

    guard = to_c_identifier(os.path.basename(output_path)).upper() + "_"

    with open(output_path, "w") as f:
        f.write(f"#ifndef {guard}\n")
        f.write(f"#define {guard}\n\n")
        f.write("#include <phx/types.h>\n\n")

        f.write(f"static const unsigned char {var_name}_data[] = {{\n")

        for i in range(0, len(data), bytes_per_line):
            chunk = data[i:i + bytes_per_line]
            line = ", ".join(f"0x{b:02x}" for b in chunk)
            f.write(f"    {line},\n")

        f.write("};\n\n")
        f.write(f"static const PHX_Size {var_name}_size = sizeof({var_name}_data);\n\n")
        f.write(f"#endif // {guard}\n")


def main() -> bool:
    dist_build = True

    argparser = argparse.ArgumentParser()

    argparser.add_argument(
        "-v", "--version",
        dest="version",
        metavar="NAME",
        type=str,
        help="Version string"
    )

    argparser.add_argument(
        "-d",
        dest="debug",
        action="store_true",
        help="Build with debug mode"
    )

    argparser.add_argument(
        "--no-root",
        dest="no_root",
        action="store_true",
        help="Don't run any Root tests"
    )

    argparser.add_argument(
        "--os",
        dest="os",
        type=str,
        choices=[
            "windows", "macos", "linux"
        ],
        default=None,
        help="Set target os"
    )
    argparser.add_argument(
        "--arch",
        dest="arch",
        type=str,
        choices=[
            "x86-64", "x86_64", "x86",
            "arm64", "arm"
        ],
        default=None,
        help="Set target arch"
    )
    argparser.add_argument(
        "--sysroot",
        dest="sysroot",
        type=str,
        default=None,
        help="Set sysroot path"
    )

    argparser.add_argument(
        "--local",
        dest="local_build",
        action="store_true",
        help="Build and optimize for the host machine"
    )

    argparser.add_argument(
        "--tests", "-t",
        dest="tests",
        type=str,
        choices=[
            "none", "minimal", "medium", "full"
        ],
        default="minimal",
        help="Set test class"
    )

    argparser.add_argument(
        "-a", "--archive",
        dest="archive",
        action="store_true",
        help="Archive the projekt"
    )
    argparser.add_argument(
        "-A", "--archive-name",
        dest="archive_name",
        metavar="NAME",
        type=str,
        help="Name of the archive to create"
    )

    args = argparser.parse_args()

    logger = buildlogger.get("ci")
    logger.setLevel(logging.DEBUG)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.DEBUG)
    console_formatter = logging.Formatter("[%(levelname)s] %(message)s")
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    if args.version:
        version = args.version
    else:
        version = get_version()

    archive_name = args.archive_name or "phx"

    match args.tests:
        case "none": test_class = TESTCLASS.NONE
        case "minimal": test_class = TESTCLASS.MINIMAL
        case "medium": test_class = TESTCLASS.MEDIUM
        case "full": test_class = TESTCLASS.FULL
        case _:
            logger.error("Invalid test class")
            return False

    os_uname = platform.system().lower()
    if (os_uname == "windows"): host_os = OS.Windows
    elif (os_uname == "darwin"): host_os = OS.macOS
    elif (os_uname == "linux"): host_os = OS.Linux
    else:
        logger.error(f"Unknown host OS uname: {os_uname}")
        return False

    cpu_arch = platform.machine().lower()
    if (cpu_arch in ["x86_64", "amd64"]): host_arch = ARCH.x86_64
    elif (cpu_arch in ["arm64", "aarch64"]): host_arch = ARCH.arm64
    else:
        logger.error(f"Unknown host architecture: {cpu_arch}")
        return False

    match args.os:
        case "windows": target_os = OS.Windows
        case "macos": target_os = OS.macOS
        case "linux": target_os = OS.Linux

        case None | _:
            if args.os is not None:
                logger.error(f"Invalid OS: {args.os}")
                return False

            target_os = host_os

    match args.arch:
        case "x86-64" | "x86_64" | "x86":
            target_arch = ARCH.x86_64
        case "arm64" | "arm":
            target_arch = ARCH.arm64

        case None | _:
            if args.arch is not None:
                logger.error(f"Invalid arch: {args.arch}")
                return False
            
            target_arch = host_arch

    local_build: bool = args.local_build

    project_dir = Path(".")
    include_dir = project_dir / "include"
    libs_dir = project_dir / "libs"
    tools_dir = project_dir / "tools"
    embed_dir = project_dir / "embed"
    third_party_dir = project_dir / "third_party"

    archives_path = project_dir / "archives"

    dist_dir = project_dir / "dist"
    general_build_dir = project_dir / ".build"

    # general_log_dir = project_dir / "logs"

    specific_build_dir = general_build_dir / ("dist_build" if dist_build else "local_build")
    # specific_log_dir = general_log_dir / ("dist_build" if dist_build else "local_build")

    compileCommandsPath = project_dir / "compile_commands.json"

    sysroot_path: str | None = args.sysroot
    if sysroot_path:
        sysroot_path = str(Path(sysroot_path).resolve())

    if local_build:
        portability = PORTABILITY.MACHINE
    else:
        portability = PORTABILITY.PORTABLE

    if args.debug:
        buildMode = BuildMode(
            target_os=target_os,
            target_arch=target_arch,
            werror=True,
            lto=False,
            pic=False,
            hidden=False,
            optimization=OPTIMIZATION.NONE,
            portability=portability,
            linking=LINKING.STATIC,
            assertions=True,
            sanitizers=True,
            debuginfo=True,
            host=HOST.FREESTANDING,
            sysroot=sysroot_path,
            project_root=str(project_dir.resolve())
        )
    else:
        buildMode = BuildMode(
            target_os=target_os,
            target_arch=target_arch,
            werror=True,
            lto=True,
            pic=False,
            hidden=False,
            optimization=OPTIMIZATION.SPEED,
            portability=portability,
            linking=LINKING.STATIC,
            assertions=False,
            sanitizers=False,
            debuginfo=False,
            host=HOST.FREESTANDING,
            sysroot=sysroot_path,
            project_root=str(project_dir.resolve())
        )

    match buildMode.target_os:
        case OS.Windows: target_os_str = "windows"
        case OS.macOS: target_os_str = "macos"
        case OS.Linux: target_os_str = "linux"

    match buildMode.target_arch:
        case ARCH.x86_64: target_arch_str = "x86_64"
        case ARCH.arm64: target_arch_str = "arm64"

    #match buildMode.optimization:
    #    case OPTIMIZATION.NONE: optimization_str = "none"
    #    case OPTIMIZATION.SPEED: optimization_str = "speed"
    #    case OPTIMIZATION.SIZE: optimization_str = "size"

    match buildMode.portability:
        case PORTABILITY.PORTABLE: portability_str = "portable"
        case PORTABILITY.MACHINE: portability_str = "machine"

    #match buildMode.linking:
    #    case LINKING.STATIC: linking_str = "static"
    #    case LINKING.DYNAMIC: linking_str = "dynamic"

    build_dir = specific_build_dir / ("debug" if args.debug else "release") / target_os_str / target_arch_str / portability_str # / optimization_str / linking_str
    # log_dir = specific_log_dir / ("debug" if args.debug else "release") / target_os_str / target_arch_str # / optimization_str / portability_str / linking_str

    buildCache = cacheModule.BuildCache(build_dir / "cache.json", logger)
    compileCommands = CompileCommands()

    buildContext = BuildContext(logger, buildCache, compileCommands)
    toolchain = Get_LLVM_Toolchain(buildContext)
    toolchain.Set_STDC("c99")
    toolchain.Set_STDCPP("c++98")
    toolchain.Add_Define("PHX_BUILD")

    try:
        # third_party
        third_party_libraries: list[ThirdPartyLibrary] = []

        third_party_library_paths = [d for d in third_party_dir.iterdir() if d.is_dir()]
        third_party_build_dir = build_dir / "third-party"

        third_party_toolchain = copy.copy(toolchain)
        third_party_toolchain.Add_Include_Directory(include_dir)
        third_party_toolchain.Add_Define("UTF8PROC_STATIC")

        third_party_build_mode = copy.copy(buildMode)
        third_party_build_mode.host = HOST.HOSTED

        for third_party_library in third_party_library_paths:
            files_path = third_party_library / "files.txt"

            code_build_dir = third_party_build_dir / third_party_library.name
            code_dir = third_party_library / "code"

            if files_path.exists():
                objects: list[Path] = []
                files = files_path.read_text()
                for file_name in files.splitlines():
                    if not file_name: continue
                    file = code_dir / file_name
                    if file.suffix == ".c":
                        object = third_party_toolchain.Compile_C_Source(third_party_build_mode, file, file.relative_to(code_dir), code_build_dir, False)
                    elif file.suffix == ".cpp":
                        object = third_party_toolchain.Compile_CPP_Source(third_party_build_mode, file, file.relative_to(code_dir), code_build_dir, False)
                    else:
                        logger.warning(f"Invalid source extension of file {file}")
                        continue
                    objects.append(object)
            else:
                objects = Build_Sources_To_Objects(logger, third_party_toolchain, third_party_build_mode, code_dir, code_build_dir, False)

            lib = ThirdPartyLibrary(
                third_party_library.name,
                third_party_library,

                [code_dir],
                objects
            )
            third_party_libraries.append(lib)

        # Embed
        embed_build_dir = build_dir / "embed"
        embed_include_dir = build_dir / "embed-include"

        expected_headers: set[Path] = set()

        embed_files = embed_dir.rglob("*.asm")
        for embed_file in embed_files:
            relative_path = embed_file.relative_to(embed_dir)

            binary = embed_build_dir / f"{embed_file.relative_to(embed_dir)}.bin"
            header = embed_include_dir / "embed" / relative_path.with_suffix(".h")
            embed_name = "_".join(relative_path.with_suffix("").parts)

            expected_headers.add(header.resolve())

            Compile_Assembly_To_Binary(buildContext, embed_file, binary)

            embed_file_hash = cacheModule.hash_files([binary], [], buildContext.logger)
            if not buildContext.buildCache.is_up_to_date(header, embed_file_hash):
                buildContext.logger.build(f"Generating header {header}")

                header.parent.mkdir(parents=True, exist_ok=True)
                generate_header(str(binary), str(header), f"embed_{embed_name}_binary")

                buildContext.buildCache.update(header, embed_file_hash)

        if embed_include_dir.exists():
            for path in embed_include_dir.rglob("*"):
                if path.is_file() and path.resolve() not in expected_headers:
                    path.unlink()

            for path in sorted(
                (p for p in embed_include_dir.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True
            ):
                if not any(path.iterdir()):
                    path.rmdir()

        # libs
        libs_build_dir = build_dir / "libs"

        ## core
        base_path = libs_dir / "core"

        base_toolchain = copy.deepcopy(toolchain)
        base_toolchain.context = toolchain.context
        base_toolchain.Add_Include_Directory(include_dir)

        base_build_mode = copy.deepcopy(buildMode)
        base_build_mode.host = HOST.FREESTANDING

        base_lib = Build_Static_Library(logger, base_toolchain, base_build_mode, base_path, [], libs_build_dir / "core", "phx-core", True)

        ## version
        version_path = libs_dir / "version"
        version_toolchain = copy.deepcopy(toolchain)
        version_toolchain.context = toolchain.context
        version_toolchain.Add_Include_Directory(include_dir)
        version_toolchain.Add_Define("VERSION", f"\"{version}\"")

        version_build_mode = copy.deepcopy(buildMode)
        version_build_mode.host = HOST.HOSTED

        version_lib = Build_Static_Library(logger, version_toolchain, version_build_mode, version_path, [], libs_build_dir / "version", "phx-version", True)

        ## charsets
        charsets_path = libs_dir / "charsets"

        charsets_toolchain = copy.deepcopy(toolchain)
        charsets_toolchain.context = toolchain.context
        charsets_toolchain.Add_Include_Directory(include_dir)

        charsets_build_mode = copy.deepcopy(buildMode)
        charsets_build_mode.host = HOST.HOSTED

        charsets_objects: list[Path] = []

        for third_party_library in third_party_libraries:
            if third_party_library.name == "utf8proc":
                for include_directory in third_party_library.include_paths:
                    charsets_toolchain.Add_Include_Directory(include_directory)
                charsets_objects.extend(third_party_library.objects)

        charsets_lib = Build_Static_Library(logger, charsets_toolchain, charsets_build_mode, charsets_path, charsets_objects, libs_build_dir / "charsets", "phx-charsets", True)

        ## native
        native_path = libs_dir / "native"

        native_toolchain = copy.deepcopy(toolchain)
        native_toolchain.context = toolchain.context
        native_toolchain.Add_Include_Directory(include_dir)

        native_build_mode = copy.deepcopy(buildMode)
        native_build_mode.host = HOST.HOSTED

        native_lib = Build_Static_Library(logger, native_toolchain, native_build_mode, native_path, [], libs_build_dir / "native", "phx-native", True)


        # Plugins
        plugins_dir = project_dir / "plugins"
        plugins_build_dir = build_dir / "plugins"

        plugins_toolchain = copy.deepcopy(toolchain)
        plugins_toolchain.context = toolchain.context
        plugins_toolchain.Add_Include_Directory(include_dir)
        plugins_toolchain.Add_Include_Directory(embed_include_dir)

        ## Disk Plugins
        disk_plugins: list[tuple[Path, str, str]] = []
        disk_plugins_dir = plugins_dir / "disk"
        disk_plugins_build_dir = plugins_build_dir / "disk"

        disk_plugins_dirs = [p for p in disk_plugins_dir.iterdir() if p.is_dir()]
        for disk_plugin_dir in disk_plugins_dirs:
            plugin_txt = disk_plugin_dir / "plugin.txt"
            plugin_name = disk_plugin_dir.name
            plugin_build_dir = disk_plugins_build_dir / plugin_name

            if not plugin_txt.exists():
                logger.warning(f"Disk Plugin {plugin_name} does not have a plugin.txt. Skipping...")
                continue

            with plugin_txt.open("r") as f:
                interface_symbol = f.read().strip()

            plugin_lib = Build_Static_Library(logger, plugins_toolchain, buildMode, disk_plugin_dir, [], plugin_build_dir, plugin_name, True)
            disk_plugins.append((plugin_lib, plugin_name, interface_symbol))

        ## Partition Plugins
        partition_plugins: list[tuple[Path, str, str]] = []
        partition_plugins_dir = plugins_dir / "partition"
        partition_plugins_build_dir = plugins_build_dir / "partition"

        partition_plugins_dirs = [p for p in partition_plugins_dir.iterdir() if p.is_dir()]
        for partition_plugin_dir in partition_plugins_dirs:
            plugin_txt = partition_plugin_dir / "plugin.txt"
            plugin_name = partition_plugin_dir.name
            plugin_build_dir = partition_plugins_build_dir / plugin_name

            if not plugin_txt.exists():
                logger.warning(f"Partition Plugin {plugin_name} does not have a plugin.txt. Skipping...")
                continue

            with plugin_txt.open("r") as f:
                interface_symbol = f.read().strip()

            plugin_lib = Build_Static_Library(logger, plugins_toolchain, buildMode, partition_plugin_dir, [], plugin_build_dir, plugin_name, True)
            partition_plugins.append((plugin_lib, plugin_name, interface_symbol))

        ## Filesystem Plugins
        filesystem_plugins: list[tuple[Path, str, str]] = []
        filesystem_plugins_dir = plugins_dir / "filesystem"
        filesystem_plugins_build_dir = plugins_build_dir / "filesystem"

        filesystem_plugins_dirs = [p for p in filesystem_plugins_dir.iterdir() if p.is_dir()]
        for filesystem_plugin_dir in filesystem_plugins_dirs:
            plugin_txt = filesystem_plugin_dir / "plugin.txt"
            plugin_name = filesystem_plugin_dir.name
            plugin_build_dir = filesystem_plugins_build_dir / plugin_name

            if not plugin_txt.exists():
                logger.warning(f"Filesystem Plugin {plugin_name} does not have a plugin.txt. Skipping...")
                continue

            with plugin_txt.open("r") as f:
                interface_symbol = f.read().strip()

            plugin_lib = Build_Static_Library(logger, plugins_toolchain, buildMode, filesystem_plugin_dir, [], plugin_build_dir, plugin_name, True)
            filesystem_plugins.append((plugin_lib, plugin_name, interface_symbol))


        ## Plugin Header
        plugin_header_include = plugins_build_dir / "include"
        plugin_header_include.mkdir(parents=True, exist_ok=True)

        plugin_header = plugin_header_include / "plugins.h"
        with plugin_header.open("w") as f:
            f.write(
                "#ifndef PHX_PLUGINS_H\n"
                "#define PHX_PLUGINS_H\n"
                "\n"
                "#ifdef __cplusplus\n"
                "extern \"C\" {\n"
                "#endif\n"
                "\n\n"
                "#include <phx/types.h>\n"
                "#include <phx/interface/disk.h>\n"
                "#include <phx/interface/partition.h>\n"
                "#include <phx/interface/filesystem.h>\n"
                "\n\n"
            )


            for _plugin_lib, _plugin_name, plugin_interface in disk_plugins:
                f.write(f"extern PHX_Disk_Interface {plugin_interface};\n")
            f.write(
                "\n"
                f"static PHX_Size PHX_Disk_InterfaceCount = {len(disk_plugins)};\n"
                "static PHX_Disk_Interface* PHX_Disk_Interfaces[] = {\n"
            )
            for i, (_plugin_lib, _plugin_name, plugin_interface) in enumerate(disk_plugins):
                comma = "," if i + 1 < len(disk_plugins) else ""
                f.write(f"    &{plugin_interface}{comma}\n")
            f.write(
                "};\n"
                "\n\n"
            )


            for _plugin_lib, _plugin_name, plugin_interface in partition_plugins:
                f.write(f"extern PHX_Partition_Interface {plugin_interface};\n")
            f.write(
                "\n"
                f"static PHX_Size PHX_Partition_InterfaceCount = {len(partition_plugins)};\n"
                "static PHX_Partition_Interface* PHX_Partition_Interfaces[] = {\n"
            )
            for i, (_plugin_lib, _plugin_name, plugin_interface) in enumerate(partition_plugins):
                comma = "," if i + 1 < len(partition_plugins) else ""
                f.write(f"    &{plugin_interface}{comma}\n")
            f.write(
                "};\n"
                "\n\n"
            )


            for _plugin_lib, _plugin_name, plugin_interface in filesystem_plugins:
                f.write(f"extern PHX_Filesystem_Interface {plugin_interface};\n")
            f.write(
                "\n"
                f"static PHX_Size PHX_Filesystem_InterfaceCount = {len(filesystem_plugins)};\n"
                "static PHX_Filesystem_Interface* PHX_Filesystem_Interfaces[] = {\n"
            )
            for i, (_plugin_lib, _plugin_name, plugin_interface) in enumerate(filesystem_plugins):
                comma = "," if i + 1 < len(filesystem_plugins) else ""
                f.write(f"    &{plugin_interface}{comma}\n")
            f.write(
                "};\n"
                "\n\n"
            )


            f.write(
                "#ifdef __cplusplus\n"
                "}\n"
                "#endif\n"
                "\n"
                "#endif // PHX_PLUGINS_H\n"
            )


        # PHX
        phxToolchain = copy.deepcopy(toolchain)
        phxToolchain.context = toolchain.context
        phxToolchain.Add_Include_Directory(include_dir)
        phxToolchain.Add_Include_Directory(tools_dir / "phx")
        phxToolchain.Add_Include_Directory(embed_include_dir)
        phxToolchain.Add_Include_Directory(plugin_header_include)

        phxBuildMode = copy.deepcopy(buildMode)
        phxBuildMode.host = HOST.HOSTED

        plugin_libs: list[Path] = []
        for plugin_lib, _plugin_name, _plugin_interface in disk_plugins:
            plugin_libs.append(plugin_lib)
        for plugin_lib, _plugin_name, _plugin_interface in partition_plugins:
            plugin_libs.append(plugin_lib)
        for plugin_lib, _plugin_name, _plugin_interface in filesystem_plugins:
            plugin_libs.append(plugin_lib)

        phx = Build_Executable(logger, phxToolchain, phxBuildMode, [*plugin_libs, native_lib, base_lib, charsets_lib, version_lib], [], tools_dir / "phx", build_dir / "tools" / "phx", "phx")


        # dist
        dist_extra = project_dir / "dist-extra"
        if dist_dir.exists():
            shutil.rmtree(str(dist_dir))
        Copy_Path(logger, dist_extra, dist_dir)

        ## README
        readme = project_dir / "README.md"
        dist_doc_readme = dist_dir / "README.md"
        Copy_Path(logger, readme, dist_doc_readme)

        ## LICENSES
        license = project_dir / "LICENSES"
        dist_license = dist_dir / "LICENSES"
        Copy_Path(logger, license, dist_license)

        ## third_party
        dist_third_party = dist_dir / "third_party"
        for third_party_library in third_party_libraries:
            dist_third_party_dir = dist_third_party / third_party_library.name
            extra_dir = third_party_library.dir / "extra"

            Copy_Path(logger, extra_dir, dist_third_party_dir)

        ## docs
        docs = project_dir / "docs"
        dist_docs = dist_dir / "docs"
        Copy_Path(logger, docs, dist_docs)

        ## bin
        bin_dir = dist_dir / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)

        ### phx
        phx_executable, _phx_executable_debug_info = phx
        bin_phx = bin_dir / phx_executable.name
        Copy_Path(logger, phx_executable, bin_phx)

    except Exception as e:
        logger.error(f"Build failed: {e}")

        buildCache.save()
        return False

    if not test(logger, project_dir, build_dir, test_class, bin_phx, host_os, not args.no_root):
        logger.error(f"Tests failed")

        buildCache.save()
        return False

    compileCommands.write(compileCommandsPath)
    buildCache.save()

    if args.archive:
        archives_path.mkdir(parents=True, exist_ok=True)
        _archive = archiveModule.archive(target_os, target_arch, dist_dir, archives_path / archive_name)
        
    return True

try:
    if not main():
        sys.exit(1)
except Exception as e:
    print(f"Error: {e}")
    sys.exit(1)
