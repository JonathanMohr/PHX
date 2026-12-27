#ifdef _WIN32
#   define _CRT_SECURE_NO_WARNINGS
#   define WIN32_LEAN_AND_MEAN
#   include <windows.h>
#   include <winioctl.h>
#   include <io.h>
#   include <stdlib.h>
#elif defined(__APPLE__) || defined(__linux__)
#   ifndef _XOPEN_SOURCE
#       define _XOPEN_SOURCE 700
#   endif
#   ifndef _DARWIN_C_SOURCE
#       define _DARWIN_C_SOURCE
#   endif
#   ifndef _FILE_OFFSET_BITS
#       define _FILE_OFFSET_BITS 64
#   endif
#   include <sys/types.h>
#   include <sys/ioctl.h>
#   include <sys/stat.h>
#   include <errno.h>
#   include <string.h>
#   include <unistd.h>

#   ifdef __APPLE__
#       include <IOKit/IOBSD.h>
#       include <IOKit/IOKitLib.h>
#       include <sys/disk.h>
#       include <fcntl.h>
#   endif

#   ifdef __linux__
#       include <linux/fs.h>
#   endif

#else

#   error "Unknown OS"

#endif

#include <phx/native/filesystem.h>

#include <stdint.h>
#include <stdio.h>

static PHX_File_Operations PHX_Native_File_Operations = {
    PHX_Native_File_Read,
    PHX_Native_File_Write,
    PHX_Native_File_Sync,
    PHX_Native_File_Close
};


static inline PHX_Result PHX_File_IsBlockDevice(FILE* file, PHX_Bool* outIsBlockDevice)
{
#if defined(_WIN32)
    const int fd = _fileno(file);
    if (fd < 0)
        return PHX_ERROR_IO;

    const intptr_t osfh = _get_osfhandle(fd);
    if (osfh == -1)
        return PHX_ERROR_IO;

    HANDLE h = (HANDLE)osfh;

    if (GetFileType(h) != FILE_TYPE_DISK)
    {
        *outIsBlockDevice = PHX_FALSE;
        return PHX_SUCCESS;
    }

    DISK_GEOMETRY_EX geo;
    DWORD returned = 0;
    if (DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX,
                        NULL, 0, &geo, sizeof(geo), &returned, NULL))
    {
        *outIsBlockDevice = (geo.Geometry.BytesPerSector != 0) ? PHX_TRUE : PHX_FALSE;
        return PHX_SUCCESS;
    }

    const DWORD err = GetLastError();
    if (err == ERROR_INVALID_FUNCTION || err == ERROR_NOT_SUPPORTED || err == ERROR_INVALID_PARAMETER)
    {
        *outIsBlockDevice = PHX_FALSE;
        return PHX_SUCCESS;
    }

    return PHX_ERROR_IO;
#elif defined(__APPLE__)
    const int fd = fileno(file);

    struct stat st;
    if (fstat(fd, &st) != 0)
        return PHX_ERROR_IO;

    if (!S_ISBLK(st.st_mode) && !S_ISCHR(st.st_mode))
    {
        *outIsBlockDevice = PHX_FALSE;
        return PHX_SUCCESS;
    }

    uint32_t bs = 0;
    if (ioctl(fd, DKIOCGETBLOCKSIZE, &bs) != 0)
    {
        if (errno == ENOTTY || errno == EINVAL) { *outIsBlockDevice = PHX_FALSE; return PHX_SUCCESS; }
        return PHX_ERROR_IO;
    }
    *outIsBlockDevice = (bs != 0) ? PHX_TRUE : PHX_FALSE;
#elif defined(__linux__)
    struct stat st;
    if (fstat(fileno(file), &st) != 0)
        return PHX_ERROR_IO;

    if (S_ISBLK(st.st_mode))
        *outIsBlockDevice = PHX_TRUE;
    else
        *outIsBlockDevice = PHX_FALSE;
#endif

    return PHX_SUCCESS;
}

typedef struct
{
    PHX_SectorSize blockSize;
    PHX_SectorSize blockCount;

    PHX_SectorSize physicalBlockSize;
} PHX_File_BlockDeviceInfo;

static inline PHX_Result PHX_File_GetBlockDeviceInfo(FILE* file, PHX_File_BlockDeviceInfo* infoOut)
{
#if defined(_WIN32)
    const int fd = _fileno(file);
    if (fd < 0)
        return PHX_ERROR_IO;

    const intptr_t osfh = _get_osfhandle(fd);
    if (osfh == -1)
        return PHX_ERROR_IO;

    HANDLE h = (HANDLE)osfh;

    if (GetFileType(h) != FILE_TYPE_DISK)
        return PHX_ERROR_INTERNAL;

    DISK_GEOMETRY_EX geo;
    DWORD returned = 0;
    if (!DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, NULL, 0, &geo, sizeof(geo), &returned, NULL))
    {
        const DWORD err = GetLastError();
        if (err == ERROR_INVALID_FUNCTION || err == ERROR_NOT_SUPPORTED)
            return PHX_ERROR_INTERNAL;
        return PHX_ERROR_IO;
    }

    const DWORD lbs = geo.Geometry.BytesPerSector;
    if (lbs == 0)
        return PHX_ERROR_IO;

    const unsigned long long bytes = (unsigned long long)geo.DiskSize.QuadPart;

    DWORD pbs = lbs;
    {
        STORAGE_PROPERTY_QUERY query;
        ZeroMemory(&query, sizeof(query));
        query.PropertyId = StorageAccessAlignmentProperty;
        query.QueryType  = PropertyStandardQuery;

        STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR align;
        ZeroMemory(&align, sizeof(align));

        DWORD ret2 = 0;
        if (DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, &query, sizeof(query), &align, sizeof(align), &ret2, NULL) && align.BytesPerPhysicalSector != 0)
        {
            pbs = align.BytesPerPhysicalSector;
        }
    }

    infoOut->blockSize = (PHX_SectorSize)lbs;
    infoOut->blockCount = (PHX_SectorSize)(bytes / lbs);
    infoOut->physicalBlockSize = (PHX_SectorSize)pbs;

#elif defined (__APPLE__)
    const int fd = fileno(file);

    struct stat st;
    if (fstat(fd, &st) != 0)
        return PHX_ERROR_IO;

    if (!S_ISBLK(st.st_mode) && !S_ISCHR(st.st_mode))
        return PHX_ERROR_INTERNAL;

    uint32_t lbs = 0;
    uint32_t pbs = 0;
    uint64_t count = 0;

    if (ioctl(fd, DKIOCGETBLOCKSIZE, &lbs) != 0 || lbs == 0) return PHX_ERROR_IO;
    if (ioctl(fd, DKIOCGETBLOCKCOUNT, &count) != 0) return PHX_ERROR_IO;
    if (ioctl(fd, DKIOCGETPHYSICALBLOCKSIZE, &pbs) != 0 || pbs == 0)
        pbs = lbs;

    infoOut->blockSize = lbs;
    infoOut->blockCount = count;
    infoOut->physicalBlockSize = pbs;
#elif defined (__linux__)
    const int fd = fileno(file);

    struct stat st;
    if (fstat(fd, &st) != 0)
        return PHX_ERROR_IO;

    if (!S_ISBLK(st.st_mode))
        return PHX_ERROR_INTERNAL;

    PHX_u64 bytes = 0;
    int lbs = 0;
    unsigned int pbs = 0;

    if (ioctl(fd, BLKGETSIZE64, &bytes) != 0) return PHX_ERROR_IO;
    if (ioctl(fd, BLKSSZGET, &lbs) != 0 || lbs <= 0) return PHX_ERROR_IO;
    if (ioctl(fd, BLKPBSZGET, &pbs) != 0 || pbs == 0) pbs = (unsigned int)lbs;
    
    infoOut->blockSize = (PHX_SectorSize)lbs;
    infoOut->blockCount = bytes / (PHX_u64)lbs;
    infoOut->physicalBlockSize = pbs;
#endif

    return PHX_SUCCESS;
}


static inline PHX_Bool PHX_File_Seek(FILE* file, PHX_FileSize pos)
{
    if (pos > INT64_MAX)
        return PHX_FALSE;
#ifdef _WIN32
    if (_fseeki64(file, (int64_t)pos, SEEK_SET) != 0)
        return PHX_FALSE;
#else
    if (fseeko(file, (int64_t)pos, SEEK_SET) != 0)
        return PHX_FALSE;
#endif
    return PHX_TRUE;
}

static PHX_Bool PHX_File_GetSize(FILE* file, PHX_FileSize* out)
{
#ifdef _WIN32
    if (_fseeki64(file, 0, SEEK_END) != 0)
        return PHX_FALSE;
    const int64_t size = _ftelli64(file);
#else
    if (fseeko(file, 0, SEEK_END) != 0)
        return PHX_FALSE;
    const int64_t size = (int64_t)ftello(file);
#endif
    if (size < 0)
        return PHX_FALSE;
    if (PHX_File_Seek(file, 0) != PHX_TRUE)
        return PHX_FALSE;

    *out = (PHX_FileSize)size;
    return PHX_TRUE;
}


PHX_DetailedResult PHX_Native_File_Open(const char* path, PHX_Native_File_Mode mode, PHX_File_Device* out, PHX_FileSize size)
{
    PHX_Result sResult;
    PHX_DetailedResult result = {PHX_SUCCESS, "?"};

    const char* cMode;
    switch (mode)
    {
        case PHX_NATIVE_FILE_MODE_READ:       cMode = "rb";  break;
        case PHX_NATIVE_FILE_MODE_READ_WRITE: cMode = "r+b"; break;
        case PHX_NATIVE_FILE_MODE_CREATE:     cMode = "w+b"; break;
        default:
            result.msg = "Invalid file mode";
            result.code = PHX_ERROR_INTERNAL;
            return result;
    }

    FILE* file;

#ifdef _MSC_VER
    const int wlen = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, NULL, 0);
    if (wlen <= 0)
    {
        result.msg = "Invalid UTF-8 in path";
        result.code = PHX_ERROR_IO;
        return result;
    }

    wchar_t* wpath = (wchar_t*)malloc((size_t)wlen * sizeof(wchar_t));
    if (!wpath)
    {
        result.msg = "Out of memory";
        result.code = PHX_ERROR_MEMORY;
        return result;
    }

    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, wpath, wlen) <= 0)
    {
        free(wpath);
        result.msg = "Invalid UTF-8 in path";
        result.code = PHX_ERROR_IO;
        return result;
    }

    wchar_t wMode[4];
    {
        size_t i = 0;
        for (; cMode[i] && i < 3; i++)
            wMode[i] = (wchar_t)cMode[i];
        wMode[i] = L'\0';
    }

    file = _wfopen(wpath, wMode);
    free(wpath);
#else
    file = fopen(path, cMode);
#endif

    if (!file)
    {
        result.msg = strerror(errno);
        result.code = PHX_ERROR_IO;
        return result;
    }

    PHX_FileSize fileSize;
    if (mode == PHX_NATIVE_FILE_MODE_CREATE)
    {
        fileSize = size;

        if (size != 0)
        {
            const PHX_u8 zero = 0;
            if (PHX_File_Seek(file, size - 1) != PHX_TRUE ||
                fwrite(&zero, 1, 1, file) != 1 ||
                fflush(file) != 0 ||
                PHX_File_Seek(file, 0) != PHX_TRUE)
            {
                fclose(file);
                result.msg = "Could not preallocate file";
                result.code = PHX_ERROR_IO;
                return result;
            }
        }

        out->blockCount = fileSize;
        out->blockSize = 1;
        out->isDevice = PHX_FALSE;
    }
    else
    {
        PHX_Bool isBlockDevice;
        if ((sResult = PHX_File_IsBlockDevice(file, &isBlockDevice)) != PHX_SUCCESS)
        {
            fclose(file);
            result.msg = "Could not get file type";
            result.code = sResult;
            return result;
        }

        if (isBlockDevice == PHX_TRUE)
        {
            if (setvbuf(file, NULL, _IONBF, 0) != 0)
            {
                fclose(file);
                result.msg = "Could not disable buffering";
                result.code = PHX_ERROR_IO;
                return result;
            }

            PHX_File_BlockDeviceInfo info;
            if ((sResult = PHX_File_GetBlockDeviceInfo(file, &info)) != PHX_SUCCESS)
            {
                fclose(file);
                result.msg = "Could not get block size and block count";
                result.code = PHX_ERROR_IO;
                return result;
            }

            out->physicalBlockSize = info.physicalBlockSize;
            out->blockSize = info.blockSize;
            out->blockCount = info.blockCount;
            out->isDevice = PHX_TRUE;
        }
        else
        {
            if (PHX_File_GetSize(file, &fileSize) != PHX_TRUE)
            {
                fclose(file);
                result.msg = "Could not get size";
                result.code = PHX_ERROR_IO;
                return result;
            }

            out->physicalBlockSize = 1;
            out->blockSize = 1;
            out->blockCount = fileSize;
            out->isDevice = PHX_FALSE;
        }
    }

    out->ops = &PHX_Native_File_Operations;
    out->file = (void*)file;
    out->readonly = (mode == PHX_NATIVE_FILE_MODE_READ) ? PHX_TRUE : PHX_FALSE;

    return result;
}

void PHX_Native_File_Close(PHX_File_Device* device)
{
    fclose((FILE*)device->file);
}



PHX_FileSize PHX_Native_File_Read(PHX_File_Device* device, void* buffer, PHX_FileSize offset, PHX_FileSize count)
{
    FILE* file = (FILE*)device->file;

    if (PHX_File_Seek(file, offset) != PHX_TRUE)
        return 0;

    uint8_t* buf = (uint8_t*)buffer;
    PHX_FileSize remaining = count;
    while (remaining > 0)
    {
        const size_t toRead = (remaining > SIZE_MAX) ? SIZE_MAX : remaining;
        size_t read = fread(buf, 1, toRead, file);
        if (read == 0)
            break;

        remaining -= read;
        buf += read;
    }

    return count - remaining;
}

PHX_FileSize PHX_Native_File_Write(PHX_File_Device* device, const void* buffer, PHX_FileSize offset, PHX_FileSize count)
{
    if (device->readonly == PHX_TRUE)
        return 0;

    FILE* file = (FILE*)device->file;

    if (PHX_File_Seek(file, offset) != PHX_TRUE)
        return 0;

    uint8_t* buf = (uint8_t*)buffer;
    PHX_FileSize remaining = count;
    while (remaining > 0)
    {
        const size_t toWrite = (remaining > SIZE_MAX) ? SIZE_MAX : remaining;
        size_t written = fwrite(buf, 1, toWrite, file);
        if (written == 0)
            break;

        remaining -= written;
        buf += written;
    }

    return count - remaining;
}


PHX_Result PHX_Native_File_Sync(PHX_File_Device* device, PHX_Bool partitioningChanged)
{
    if (device->readonly == PHX_TRUE)
        return PHX_SUCCESS;

    FILE* file = (FILE*)device->file;

    if (fflush(file) != 0)
        return PHX_ERROR_IO;

#ifdef _WIN32
    HANDLE handle = (HANDLE)_get_osfhandle(_fileno(file));
    if (handle == INVALID_HANDLE_VALUE)
        return PHX_ERROR_INTERNAL;

    if (!FlushFileBuffers(handle))
        return PHX_ERROR_IO;

    DWORD bytesReturned = 0;
    if (device->isDevice == PHX_TRUE && partitioningChanged == PHX_TRUE && !DeviceIoControl(handle, IOCTL_DISK_UPDATE_PROPERTIES, NULL, 0, NULL, 0, &bytesReturned, NULL))
    {
        DWORD err = GetLastError();
        if (err == ERROR_BUSY || err == ERROR_SHARING_VIOLATION)
            return PHX_ERROR_BUSY;
        return PHX_ERROR_IO;
    }
#elif defined(__APPLE__)
    const int fileFd = fileno(file);

    if (device->isDevice == PHX_TRUE)
    {
        if (fsync(fileFd) != 0 || ioctl(fileFd, DKIOCSYNCHRONIZECACHE) != 0)
            return PHX_ERROR_IO;
    }
    else if (fcntl(fileFd, F_FULLFSYNC) != 0)
    {
        if (errno != ENOTSUP && errno != ENOTTY && errno != EINVAL)
            return PHX_ERROR_IO;
        if (fsync(fileFd) != 0)
            return PHX_ERROR_IO;
    }

    // TODO: Check
    (void)partitioningChanged;
#else // Linux
    const int fileFd = fileno(file);

    if (fsync(fileFd) != 0)
    {
        if (errno == EIO)
            return PHX_ERROR_IO;
        return PHX_ERROR_OTHER;
    }

    if (device->isDevice == PHX_TRUE && partitioningChanged == PHX_TRUE && ioctl(fileFd, BLKRRPART) < 0)
    {
        if (errno == EBUSY)
            return PHX_ERROR_BUSY;
        return PHX_ERROR_OTHER;
    }
#endif

    return PHX_SUCCESS;
}
