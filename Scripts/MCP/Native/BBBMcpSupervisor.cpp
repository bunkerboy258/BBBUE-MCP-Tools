#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <windows.h>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <string>
#include <vector>
#include "ThirdParty/yyjson/yyjson.h"

namespace
{
    /** @return 自动释放的 Windows 内核句柄 */
    struct Handle
    {
        HANDLE value = nullptr;

        ~Handle()
        {
            if (value && value != INVALID_HANDLE_VALUE)
            {
                CloseHandle(value);
            }
        }
    };

    /** @return 自动释放的本地连接 */
    struct Socket
    {
        SOCKET value = INVALID_SOCKET;

        ~Socket()
        {
            if (value != INVALID_SOCKET)
            {
                closesocket(value);
            }
        }
    };

    /** @param value 命令行参数 @return 遵循 Windows 参数规则的引用文本 */
    std::wstring Quote(const std::wstring& value)
    {
        std::wstring result = L"\"";
        size_t slashes = 0;
        for (wchar_t character : value)
        {
            if (character == L'\\')
            {
                ++slashes;
                continue;
            }
            if (character == L'"')
            {
                result.append(slashes * 2 + 1, L'\\');
                result.push_back(character);
                slashes = 0;
                continue;
            }
            result.append(slashes, L'\\');
            slashes = 0;
            result.push_back(character);
        }
        result.append(slashes * 2, L'\\');
        result.push_back(L'"');
        return result;
    }

    /** @param port 服务端口 @return 服务身份和协议均有效 */
    bool Healthy(unsigned short port)
    {
        Socket connection{socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)};
        if (connection.value == INVALID_SOCKET)
        {
            return false;
        }
        DWORD timeout = 2000;
        if (setsockopt(connection.value, SOL_SOCKET, SO_RCVTIMEO,
            reinterpret_cast<const char*>(&timeout), sizeof(timeout)) == SOCKET_ERROR ||
            setsockopt(connection.value, SOL_SOCKET, SO_SNDTIMEO,
            reinterpret_cast<const char*>(&timeout), sizeof(timeout)) == SOCKET_ERROR)
        {
            return false;
        }
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(port);
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (connect(connection.value, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) == SOCKET_ERROR)
        {
            return false;
        }
        std::string request = "GET /health HTTP/1.0\r\nHost: 127.0.0.1:" +
            std::to_string(port) + "\r\nConnection: close\r\n\r\n";
        size_t sent = 0;
        while (sent < request.size())
        {
            int count = send(connection.value, request.data() + sent,
                static_cast<int>(request.size() - sent), 0);
            if (count <= 0)
            {
                return false;
            }
            sent += count;
        }
        std::string response;
        response.reserve(1024);
        char buffer[8192];
        for (;;)
        {
            int count = recv(connection.value, buffer, sizeof(buffer), 0);
            if (count < 0)
            {
                return false;
            }
            if (!count)
            {
                break;
            }
            response.append(buffer, static_cast<size_t>(count));
            if (response.size() > 81920)
            {
                return false;
            }
        }
        size_t separator = response.find("\r\n\r\n");
        if (separator == std::string::npos || separator > 16384 ||
            response.size() - separator - 4 > 65536 ||
            (response.compare(0, 13, "HTTP/1.0 200 ") != 0 && response.compare(0, 13, "HTTP/1.1 200 ") != 0))
        {
            return false;
        }
        yyjson_doc* document = yyjson_read(response.data() + separator + 4, response.size() - separator - 4, 0);
        yyjson_val* root = yyjson_doc_get_root(document);
        yyjson_val* service = yyjson_obj_get(root, "service");
        yyjson_val* protocol = yyjson_obj_get(root, "protocol");
        bool valid = yyjson_is_obj(root) && yyjson_equals_str(service, "BBB-MCP") &&
            yyjson_is_int(protocol) && yyjson_get_int(protocol) == 6;
        yyjson_doc_free(document);
        return valid;
    }

    /** @param python Python 程序 @param script 服务入口 @param directory 状态目录 @param port 端口 @return 启动检查的退出码 */
    DWORD Ensure(const std::wstring& python, const std::wstring& script,
        const std::wstring& directory, unsigned short port)
    {
        std::wstring command = Quote(python) + L" -B " + Quote(script) + L" --ensure --directory " +
            Quote(directory) + L" --port " + std::to_wstring(port);
        STARTUPINFOW startup{};
        startup.cb = sizeof(startup);
        PROCESS_INFORMATION process{};
        if (!CreateProcessW(python.c_str(), command.data(), nullptr, nullptr, FALSE,
            CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process))
        {
            return GetLastError();
        }
        Handle child{process.hProcess};
        Handle thread{process.hThread};
        WaitForSingleObject(child.value, INFINITE);
        DWORD result = 1;
        GetExitCodeProcess(child.value, &result);
        return result;
    }

    /** @param directory 状态目录 @param result 启动检查退出码 @return 追加一条有界错误日志 */
    void LogFailure(const std::wstring& directory, DWORD result)
    {
        std::wstring path = directory + L"\\supervisor-native.log";
        Handle file{CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr,
            OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr)};
        if (file.value == INVALID_HANDLE_VALUE)
        {
            return;
        }
        LARGE_INTEGER length{};
        if (GetFileSizeEx(file.value, &length) && length.QuadPart > 262144)
        {
            SetFilePointer(file.value, 0, nullptr, FILE_BEGIN);
            SetEndOfFile(file.value);
        }
        SetFilePointer(file.value, 0, nullptr, FILE_END);
        SYSTEMTIME now{};
        GetSystemTime(&now);
        char line[160];
        int count = sprintf_s(line, "%04u-%02u-%02uT%02u:%02u:%02uZ service_supervision_retry exit_code=%lu\r\n",
            now.wYear, now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond, result);
        DWORD written = 0;
        if (count > 0)
        {
            WriteFile(file.value, line, static_cast<DWORD>(count), &written, nullptr);
        }
    }
}

/** @return 当前用户的轻量独立服务守护进程退出码 */
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    std::vector<std::wstring> arguments(__wargv, __wargv + __argc);
    std::wstring python;
    std::wstring script;
    std::wstring directory;
    unsigned short port = 8000;
    bool once = false;
    for (size_t index = 1; index < arguments.size(); ++index)
    {
        const auto& key = arguments[index];
        if (key == L"--once")
        {
            once = true;
            continue;
        }
        if (++index >= arguments.size())
        {
            return 2;
        }
        const auto& value = arguments[index];
        if (key == L"--python")
        {
            python = value;
            continue;
        }
        if (key == L"--script")
        {
            script = value;
            continue;
        }
        if (key == L"--directory")
        {
            directory = value;
            continue;
        }
        if (key == L"--port")
        {
            wchar_t* end = nullptr;
            unsigned long number = wcstoul(value.c_str(), &end, 10);
            if (!end || *end || number == 0 || number > 65535)
            {
                return 2;
            }
            port = static_cast<unsigned short>(number);
            continue;
        }
        return 2;
    }
    if (python.empty() || script.empty() || directory.empty())
    {
        return 2;
    }
    std::wstring name = L"Local\\BBBMcpSupervisor_" + std::to_wstring(port);
    Handle mutex{CreateMutexW(nullptr, FALSE, name.c_str())};
    if (!mutex.value)
    {
        return 3;
    }
    if (GetLastError() == ERROR_ALREADY_EXISTS)
    {
        return 0;
    }
    WSADATA sockets{};
    if (WSAStartup(MAKEWORD(2, 2), &sockets) != 0)
    {
        return 4;
    }
    for (;;)
    {
        if (!Healthy(port))
        {
            if (once)
            {
                return 1;
            }
            DWORD result = Ensure(python, script, directory, port);
            if (result)
            {
                LogFailure(directory, result);
            }
        }
        if (once)
        {
            return 0;
        }
        Sleep(3000);
    }
}
