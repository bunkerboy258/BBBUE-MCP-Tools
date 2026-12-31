#pragma once
#pragma comment(lib, "user32.lib")

namespace
{
    /** 通过已登记进程的命名管道操作当前模态窗口 */
    class Dialogs
    {
        std::mutex lock;

        static std::string Exchange(const HostIdentity& host, const std::string& payload)
        {
            if (payload.size() > 8192 || host.url.size() < 41) throw Rejection{"DIALOG_REQUEST_SIZE"};
            auto token = host.url.substr(host.url.size() - 32);
            if (token.find_first_not_of("0123456789abcdef") != std::string::npos) throw Rejection{"DIALOG_HOST_IDENTITY"};
            auto name = L"\\\\.\\pipe\\BBBMcpDialog-" + std::to_wstring(host.pid) + L"-" + Wide(token);
            using Handle = std::unique_ptr<void, decltype(&CloseHandle)>;
            Handle channel(CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING,
                FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, nullptr), CloseHandle);
            if (channel.get() == INVALID_HANDLE_VALUE) throw Rejection{"DIALOG_BRIDGE_UNAVAILABLE"};
            ULONG pid = 0;
            if (!GetNamedPipeServerProcessId(channel.get(), &pid) || pid != host.pid || !host.Live())
                throw Rejection{"DIALOG_BRIDGE_IDENTITY_CHANGED"};
            Handle event(CreateEventW(nullptr, TRUE, FALSE, nullptr), CloseHandle);
            if (!event) throw Rejection{"DIALOG_BRIDGE_IO_FAILED"};
            auto deadline = GetTickCount64() + 1500;
            auto transfer = [&](bool write, void* data, DWORD length)
            {
                char* bytes = static_cast<char*>(data);
                while (length)
                {
                    OVERLAPPED operation{};
                    operation.hEvent = event.get();
                    ResetEvent(event.get());
                    DWORD count = 0;
                    auto ok = write ? WriteFile(channel.get(), bytes, length, &count, &operation) :
                        ReadFile(channel.get(), bytes, length, &count, &operation);
                    if (!ok && GetLastError() != ERROR_IO_PENDING) throw Rejection{"DIALOG_BRIDGE_IO_FAILED"};
                    auto now = GetTickCount64();
                    if (WaitForSingleObject(event.get(), now < deadline ? static_cast<DWORD>(deadline-now) : 0) != WAIT_OBJECT_0)
                    {
                        CancelIoEx(channel.get(), &operation);
                        GetOverlappedResult(channel.get(), &operation, &count, TRUE);
                        throw Rejection{"DIALOG_BRIDGE_TIMEOUT"};
                    }
                    if (!GetOverlappedResult(channel.get(), &operation, &count, FALSE) || !count || count > length)
                        throw Rejection{"DIALOG_BRIDGE_IO_FAILED"};
                    length -= count;
                    bytes += count;
                }
            };
            DWORD size = static_cast<DWORD>(payload.size());
            std::string data(reinterpret_cast<char*>(&size), sizeof(size));
            data += payload;
            transfer(true, data.data(), static_cast<DWORD>(data.size()));
            transfer(false, &size, sizeof(size));
            if (size < 2 || size > 262144) throw Rejection{"DIALOG_BRIDGE_RESPONSE_SIZE"};
            data.resize(size);
            transfer(false, data.data(), size);
            auto reply = Parse(data);
            auto* snapshot = yyjson_obj_get(yyjson_doc_get_root(reply.get()), "snapshot");
            if (yyjson_get_uint(yyjson_obj_get(snapshot, "pid")) != host.pid) throw Rejection{"DIALOG_BRIDGE_IDENTITY_CHANGED"};
            return data;
        }

        static std::string Id(HWND window)
        {
            return std::to_string(reinterpret_cast<uintptr_t>(window));
        }

        static std::string Label(HWND window, bool kind = false)
        {
            wchar_t value[1001]{};
            if (kind) GetClassNameW(window, value, 1001);
            else GetWindowTextW(window, value, 1001);
            char utf8[4096]{};
            WideCharToMultiByte(CP_UTF8, 0, value, -1, utf8, sizeof(utf8), nullptr, nullptr);
            return utf8;
        }

        struct Window
        {
            DWORD pid;
            HWND dialog = nullptr;
            std::vector<HWND> buttons;
            std::string text;
        };

        static BOOL CALLBACK Visit(HWND window, LPARAM context)
        {
            auto* match = reinterpret_cast<Window*>(context);
            DWORD pid = 0;
            GetWindowThreadProcessId(window, &pid);
            if (pid != match->pid || !IsWindowVisible(window)) return TRUE;
            auto owner = GetWindow(window, GW_OWNER);
            if (!owner || IsWindowEnabled(owner) || Label(window, true) != "#32770") return TRUE;
            match->dialog = window;
            return FALSE;
        }

        static BOOL CALLBACK Child(HWND window, LPARAM context)
        {
            auto* match = reinterpret_cast<Window*>(context);
            DWORD pid = 0;
            GetWindowThreadProcessId(window, &pid);
            if (pid != match->pid || !IsWindowVisible(window)) return TRUE;
            auto kind = Label(window, true);
            if (kind == "Button" && IsWindowEnabled(window) && match->buttons.size() < 64) match->buttons.push_back(window);
            if (kind == "Static" && match->text.size() < 32768)
            {
                if (!match->text.empty()) match->text += ",";
                match->text += Quote(Label(window));
            }
            return TRUE;
        }

    public:
        std::string Resolve(const HostIdentity& host, const std::string& request, const std::string& dialog = {},
            const std::string& button = {})
        {
            std::lock_guard<std::mutex> guard(lock);
            if (!host.pid || !host.Live()) throw Rejection{"EDITOR_OFFLINE"};
            bool respond = !request.empty();
            std::string data;
            try { data = Exchange(host, "{\"action\":\"inspect\"}"); }
            catch (const Rejection& reason)
            {
                if (reason.code != "DIALOG_BRIDGE_UNAVAILABLE" && reason.code != "DIALOG_BRIDGE_TIMEOUT") throw;
            }
            auto state = Parse(data);
            auto* snapshot = yyjson_obj_get(yyjson_doc_get_root(state.get()), "snapshot");
            std::string prefix = "{\"status\":\"blocked\",\"code\":\"EDITOR_DIALOG_OPEN\",\"dialog\":";
            if (yyjson_is_true(yyjson_obj_get(snapshot, "open")))
            {
                if (!respond) return prefix + "{\"kind\":\"slate\"," + Encode(snapshot).substr(1) + "}";
                if (Text(yyjson_obj_get(snapshot, "id")) != dialog) throw Rejection{"DIALOG_SNAPSHOT_CHANGED"};
                auto* buttons = yyjson_obj_get(snapshot, "buttons");
                yyjson_val* item;
                size_t i, n;
                yyjson_arr_foreach(buttons, i, n, item)
                {
                    if (Text(yyjson_obj_get(item, "id")) != button) continue;
                    return Exchange(host, "{\"action\":\"respond\",\"dialog\":" + Quote(dialog) +
                        ",\"button\":" + Quote(button) + ",\"request\":" + Quote(request) + "}");
                }
                throw Rejection{"DIALOG_SNAPSHOT_CHANGED"};
            }
            Window current{};
            current.pid = host.pid;
            EnumWindows(Visit, reinterpret_cast<LPARAM>(&current));
            if (current.dialog)
            {
                EnumChildWindows(current.dialog, Child, reinterpret_cast<LPARAM>(&current));
                auto item = "{\"kind\":\"native\",\"window\":" + Quote(Id(current.dialog)) + ",\"title\":" +
                    Quote(Label(current.dialog)) + ",\"text\":[" + current.text + "],\"buttons\":[";
                HWND choice = nullptr;
                for (auto handle : current.buttons)
                {
                    if (item.back() != '[') item += ",";
                    item += "{\"id\":" + Quote(Id(handle)) + ",\"label\":" + Quote(Label(handle)) + "}";
                    if (Id(handle) == button) choice = handle;
                }
                item += "]";
                auto token = "native-" + Digest(item).substr(0,24);
                if (!respond) return prefix + item + ",\"id\":" + Quote(token) + "}}";
                if (dialog != token || !choice || !host.Live() || !IsWindowEnabled(choice) || !IsChild(current.dialog, choice))
                    throw Rejection{"DIALOG_SNAPSHOT_CHANGED"};
                if (!PostMessageW(GetParent(choice), WM_COMMAND, GetDlgCtrlID(choice), reinterpret_cast<LPARAM>(choice)))
                    throw Rejection{"DIALOG_OPTION_DISPATCH_FAILED"};
                return "{\"status\":\"dispatched\",\"next\":{\"tool\":\"control\",\"arguments\":{\"action\":\"inspect_dialog\"}}}";
            }
            if (respond) throw Rejection{"DIALOG_SNAPSHOT_CHANGED"};
            if (data.empty()) return "{\"status\":\"unknown\",\"bridge\":\"DIALOG_BRIDGE_UNAVAILABLE\"}";
            auto* outcome = yyjson_obj_get(yyjson_doc_get_root(state.get()), "outcome");
            return "{\"status\":\"clear\",\"outcome\":" + (outcome ? Encode(outcome) : "null") + "}";
        }
    };
}
