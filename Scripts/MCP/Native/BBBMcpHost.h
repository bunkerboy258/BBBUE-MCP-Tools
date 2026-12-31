#pragma once
#include "BBBMcpLoopback.h"
#include "BBBMcpPayload.h"
#include "BBBMcpAssets.h"
#include <tlhelp32.h>
#include <shellapi.h>
#include <winternl.h>
#pragma comment(lib, "Shell32.lib")
#pragma comment(lib, "ntdll.lib")
#include <filesystem>
#include <fstream>
#include <map>

namespace
{
    namespace fs = std::filesystem;

    std::wstring Wide(const std::string& input)
    {
        if (input.empty()) return {};
        int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(), static_cast<int>(input.size()), nullptr, 0);
        if (n <= 0) throw Rejection{"INVALID_UTF8"};
        std::wstring result(static_cast<size_t>(n), 0);
        MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(), static_cast<int>(input.size()), result.data(), n);
        return result;
    }

    struct HostIdentity
    {
        DWORD pid = 0;
        std::string created, url;
        fs::path project, editor;

#ifndef BBB_MCP_FIXTURE
        enum class Match { Other, Editor, Unknown };

        Match ProjectOf(HANDLE process) const
        {
            ULONG size = 0;
            constexpr auto commandLine = static_cast<PROCESSINFOCLASS>(60);
            NtQueryInformationProcess(process, commandLine, nullptr, 0, &size);
            if (size < sizeof(UNICODE_STRING) || size > 131072) return Match::Unknown;
            std::vector<unsigned char> storage(size);
            if (NtQueryInformationProcess(process, commandLine, storage.data(), size, &size) < 0) return Match::Unknown;
            auto* text = reinterpret_cast<const UNICODE_STRING*>(storage.data());
            if (!text->Length || !text->Buffer) return Match::Unknown;
            std::wstring command(text->Buffer,text->Length / sizeof(wchar_t));
            int count = 0;
            auto* values = CommandLineToArgvW(command.c_str(),&count);
            if (!values) return Match::Unknown;
            std::unique_ptr<void,decltype(&LocalFree)> release(values,LocalFree);
            Match match = Match::Unknown;
            for (int index = 1; index < count; ++index)
            {
                auto value = values[index];
                if (!_wcsicmp(value,L"-game") || !_wcsicmp(value,L"-server") || !_wcsnicmp(value,L"-run=",5))
                    return Match::Other;
                if (!_wcsnicmp(value,L"-project=",9)) value += 9;
                fs::path candidate(value);
                if (_wcsicmp(candidate.extension().c_str(),L".uproject")) continue;
                if (!candidate.is_absolute()) continue;
                std::error_code error;
                bool same = fs::equivalent(candidate,project,error);
                if (!error) match = same ? Match::Editor : Match::Other;
            }
            return match;
        }
#endif

        bool Exclusive() const
        {
            if (!Live()) return false;
#ifdef BBB_MCP_FIXTURE
            return true;
#else
            std::unique_ptr<void, decltype(&CloseHandle)> list(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0), CloseHandle);
            PROCESSENTRY32W row{};
            row.dwSize = sizeof(row);
            if (list.get() == INVALID_HANDLE_VALUE || !Process32FirstW(list.get(), &row)) return false;
            do
            {
                if (row.th32ProcessID == pid || _wcsicmp(row.szExeFile,L"UnrealEditor.exe")) continue;
                std::unique_ptr<void,decltype(&CloseHandle)> other(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,row.th32ProcessID),CloseHandle);
                if (!other || ProjectOf(other.get()) != Match::Other) return false;
            }
            while (Process32NextW(list.get(), &row));
            return GetLastError() == ERROR_NO_MORE_FILES;
#endif
        }

        bool Live() const
        {
            std::unique_ptr<void, decltype(&CloseHandle)> handle(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid), CloseHandle);
            FILETIME start{}, end{}, kernel{}, user{};
            wchar_t image[32768];
            DWORD size = 32768;
            if (!handle || WaitForSingleObject(handle.get(), 0) != WAIT_TIMEOUT ||
                !GetProcessTimes(handle.get(), &start, &end, &kernel, &user) ||
                !QueryFullProcessImageNameW(handle.get(), 0, image, &size)) return false;
            uint64_t birth = (static_cast<uint64_t>(start.dwHighDateTime) << 32) | start.dwLowDateTime;
#ifdef BBB_MCP_FIXTURE
            constexpr auto expected = L"python.exe";
            if (project.filename() != L"Fixture.uproject") return false;
#else
            constexpr auto expected = L"UnrealEditor.exe";
            if (ProjectOf(handle.get()) != Match::Editor) return false;
#endif
            return std::to_string(birth) == created && _wcsicmp(image, editor.c_str()) == 0 &&
                _wcsicmp(editor.filename().c_str(), expected) == 0;
        }
    };

    HostIdentity Discover(const fs::path& project)
    {
        HostIdentity selected;
        if (project.empty()) return selected;
        auto directory = project.parent_path() / L"Saved/McpState/hosts";
        if (!fs::exists(directory)) return selected;
        for (const auto& item : fs::directory_iterator(directory))
        {
            if (item.path().extension() != ".json" || item.is_symlink() || !item.is_regular_file() || item.file_size() > 16384) continue;
            std::ifstream input(item.path(), std::ios::binary);
            std::string body(std::istreambuf_iterator<char>(input), {});
            auto json = Parse(body);
            auto* root = yyjson_doc_get_root(json.get());
            HostIdentity found;
            auto pid = yyjson_get_uint(yyjson_obj_get(root, "process_id"));
            if (!pid || pid > MAXDWORD || item.path().stem() != std::to_string(pid) || Text(yyjson_obj_get(root, "role")) != "editor") continue;
            found.pid = static_cast<DWORD>(pid);
            found.created = Text(yyjson_obj_get(root, "created"));
            found.url = Text(yyjson_obj_get(root, "backend_url"));
            found.project = Wide(Text(yyjson_obj_get(root, "project_file")));
            found.editor = Wide(Text(yyjson_obj_get(root, "editor_path")));
            if (_wcsicmp(project.c_str(), found.project.c_str()) || !found.Live()) continue;
            if (selected.pid) throw Rejection{"HOST_HANDOVER_PENDING"};
            selected = std::move(found);
        }
        return selected;
    }

    class Connection
    {
        Loopback channel;
        std::string path, session;
        uint64_t sequence = 0;

        Json Post(const std::string& method, const std::string& params, bool notification = false, Payload* large = nullptr, unsigned timeout = 5000)
        {
            auto id = ++sequence;
            std::string data = "{\"jsonrpc\":\"2.0\",\"method\":" + Quote(method) + ",\"params\":" + params +
                (notification ? "" : ",\"id\":" + std::to_string(id)) + "}";
            std::string body, field;
            Json reply(nullptr, yyjson_doc_free);
            bool spill = false, line = false, dataField = false;
            auto append = [&](const char* bytes, size_t size)
            {
                if (!spill && large && body.size() + size > 32768)
                {
                    large->Append(body.data(), body.size());
                    spill = true;
                    body.clear();
                }
                if (spill) large->Append(bytes, size);
                else body.append(bytes, size);
                if (body.size() > 4194304) throw Rejection{"HOST_RESPONSE_TOO_LARGE"};
            };
            channel.Post(path, session, method == "initialize", data, timeout, [&](const char* block, size_t count, bool stream)
            {
                if (notification) return false;
                if (!stream)
                {
                    append(block,count);
                    return false;
                }
                size_t pos = 0;
                while (pos < count)
                {
                    auto* newline = static_cast<const char*>(memchr(block + pos, '\n', count - pos));
                    auto end = newline ? static_cast<size_t>(newline - block) : count;
                    if (end > pos && block[end - 1] == '\r') --end;
                    if (end > pos) line = true;
                    while (pos < end && field.size() < 5) field += block[pos++];
                    dataField = field == "data:";
                    if (dataField && end > pos) append(block + pos, end - pos);
                    if (!newline) break;
                    pos = static_cast<size_t>(newline - block) + 1;
                    if (dataField) append("\n",1);
                    if (!line && (spill || !body.empty()))
                    {
                        if (spill) return true;
                        auto result = Parse(body);
                        body.clear();
                        auto* root = yyjson_doc_get_root(result.get());
                        if (Text(yyjson_obj_get(root, "method")) == "notifications/tools/list_changed") throw Rejection{"TOOLSET_UPDATE_REQUIRED"};
                        if (yyjson_get_uint(yyjson_obj_get(root, "id")) == id)
                        {
                            reply = std::move(result);
                            return true;
                        }
                    }
                    field.clear();
                    line = false;
                }
                return false;
            });
            if (notification) return Parse("{}");
            if (reply) return reply;
            if (spill)
            {
                large->Decode(id);
                return Parse("{}");
            }
            auto result = Parse(body);
            if (yyjson_get_uint(yyjson_obj_get(yyjson_doc_get_root(result.get()), "id")) != id)
                throw Rejection{"HOST_RESPONSE_INVALID"};
            return result;
        }

    public:
        explicit Connection(const std::string& url)
        {
            constexpr std::string_view prefix = "http://127.0.0.1:";
            auto split = url.find('/', prefix.size());
            unsigned port = 0;
            if (url.compare(0, prefix.size(), prefix) || split == std::string::npos ||
                url.substr(split, 9) != "/bbb-mcp-" || url.size() != split + 41 ||
                url.find_first_not_of("0123456789abcdef", split + 9) != std::string::npos) throw Rejection{"HOST_ENDPOINT_INVALID"};
            auto parsed = std::from_chars(url.data() + prefix.size(), url.data() + split, port);
            if (parsed.ec != std::errc{} || parsed.ptr != url.data() + split || !port || port > 65535)
                throw Rejection{"HOST_ENDPOINT_INVALID"};
            path = url.substr(split);
            channel.SetPort(port);
            auto hello = Post("initialize", R"({"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"bbb-mcp","version":"7"}})");
            if (!yyjson_obj_get(yyjson_obj_get(yyjson_doc_get_root(hello.get()), "result"), "protocolVersion")) throw Rejection{"HOST_CONNECT_FAILED"};
            Post("notifications/initialized", "{}", true);
        }

        std::string Call(const std::string& name, const std::string& args, Payload* large = nullptr, unsigned timeout = 5000)
        {
            auto doc = Post("tools/call", "{\"name\":" + Quote(name) + ",\"arguments\":" + args + "}", false, large, timeout);
            if (large && large->Size()) return {};
            auto* result = yyjson_obj_get(yyjson_doc_get_root(doc.get()), "result");
            auto* value = yyjson_obj_get(result, "structuredContent");
            if (!value) value = yyjson_obj_get(yyjson_arr_get_first(yyjson_obj_get(result, "content")), "text");
            if (!value) throw Rejection{"UE_CALL_FAILED"};
            std::string json = Encode(value);
            for (int depth = 0; depth < 4; depth++)
            {
                auto data = Parse(json);
                auto* node = yyjson_doc_get_root(data.get());
                if (!node) throw Rejection{"HOST_RESPONSE_INVALID"};
                if (yyjson_is_str(node))
                {
                    std::string nested = Text(node);
                    if (nested.rfind("MCP 业务失败: ", 0) == 0) nested.erase(0, sizeof("MCP 业务失败: ")-1);
                    if (nested.rfind("Not run: the Unreal Editor is showing a modal dialog,",0) == 0)
                        throw Rejection{"EDITOR_DIALOG_OPEN",{},true};
                    if (nested.rfind("Not run: the Unreal Editor is running a slow task,",0) == 0)
                        throw Rejection{"EDITOR_SLOW_TASK",{},true};
                    if (!Parse(nested)) break;
                    json = std::move(nested);
                }
                else if (auto* inner = yyjson_obj_get(node, "returnValue")) json = Encode(inner);
                else
                {
                    auto* error = yyjson_obj_get(node, "error");
                    if (yyjson_is_false(yyjson_obj_get(node, "success")) || (error && !yyjson_is_null(error) &&
                        !yyjson_is_false(error) && (!yyjson_is_str(error) || yyjson_get_len(error))) ||
                        (Text(yyjson_obj_get(node, "status")) == "rejected" && !yyjson_obj_get(node, "batch")))
                    {
                        auto code = Text(yyjson_obj_get(node, "code"));
                        if (code.empty() || code.size() > 96 || code.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789") != std::string::npos)
                            code = "UE_BUSINESS_FAILURE";
                        auto* evidence = yyjson_obj_get(node, "execution");
                        auto* move = yyjson_obj_get(yyjson_obj_get(evidence, "details"), "recovery");
                        auto state = Text(yyjson_obj_get(evidence, "state"));
                        throw Rejection{code, state == "partial" && yyjson_is_obj(move) ? Encode(move) : "", state == "rejected"};
                    }
                    break;
                }
            }
            if (yyjson_get_bool(yyjson_obj_get(result, "isError"))) throw Rejection{"UE_CALL_FAILED"};
            return json;
        }
    };

    class Host
    {
        fs::path project;
        std::string source, indexedHost;
        HostIdentity active;
        std::unique_ptr<Connection> channel;
        std::map<std::string, std::string> names;
        std::mutex mutex;
        ULONGLONG nextProbe = 0;
        std::string snapshot;
        std::string activity;
        std::mutex viewLock;
        std::string previous;

        std::string Publish(const std::string& text)
        {
            std::lock_guard<std::mutex> guard(viewLock);
            previous = text;
            return text;
        }

        void Toolsets()
        {
            auto listing = Parse(channel->Call("list_toolsets", "{}"));
            auto text = Text(yyjson_doc_get_root(listing.get()));
            names.clear();
            for (size_t pos = 0; pos < text.size();)
            {
                auto end = text.find('\n', pos);
                if (text.compare(pos, 2, "- ") == 0)
                {
                    size_t start = pos + 2;
                    auto name = text.substr(start, text.find_first_of(": \r\n\t", start) - start);
                    auto dot = name.rfind('.');
                    if (dot != std::string::npos)
                    {
                        auto definition = name.substr(dot + 1);
                        auto suffix = definition.rfind("_0x");
                        if (suffix != std::string::npos && suffix + 11 == definition.size()) definition.resize(suffix);
                        if (!names.emplace(definition, name).second) names[definition].clear();
                    }
                }
                if (end == std::string::npos) break;
                pos = end + 1;
            }
        }

        std::string Invoke(const std::string& definition, const std::string& name, const std::string& arguments, Payload* large = nullptr)
        {
            if (!active.Live()) throw Rejection{"HOST_PROCESS_OFFLINE"};
            auto found = names.find(definition);
            if (found == names.end() || found->second.empty()) throw Rejection{"TOOLSET_UPDATE_REQUIRED"};
            return channel->Call("call_tool", "{\"toolset_name\":" + Quote(found->second) +
                ",\"tool_name\":" + Quote(name) + ",\"arguments\":" + arguments + "}", large, name == "inspect_editor_activity" ? 2000 : 600000);
        }

        std::string Probe()
        {
            auto current = Discover(project);
            if (!current.pid) throw Rejection{"EDITOR_OFFLINE"};
#ifndef BBB_MCP_FIXTURE
            if (indexedHost != std::to_string(current.pid) + ":" + current.created) throw Rejection{"HOST_INDEX_REQUIRED"};
#endif
            if (!channel || active.pid != current.pid || active.created != current.created || active.url != current.url)
            {
                active = current;
                channel = std::make_unique<Connection>(active.url);
                Toolsets();
            }
            auto json = Invoke("BBBMcpTaskToolset", "inspect_editor_activity", "{}");
            auto doc = Parse(json);
            auto* value = yyjson_doc_get_root(doc.get());
            if (yyjson_get_uint(yyjson_obj_get(value, "process_id")) != active.pid ||
                _wcsicmp(project.parent_path().c_str(), Wide(Text(yyjson_obj_get(value, "project_root"))).c_str()))
                throw Rejection{"HOST_IDENTITY_CHANGED"};
            if (Text(yyjson_obj_get(value, "source_version")) != source ||
                Text(yyjson_obj_get(value, "disk_version")) != source) throw Rejection{"TOOLSET_UPDATE_REQUIRED"};
            if (!yyjson_is_arr(yyjson_obj_get(value, "dirty_packages")) || !yyjson_is_arr(yyjson_obj_get(value, "activities")) ||
                !yyjson_is_bool(yyjson_obj_get(value, "pie_active"))) throw Rejection{"HOST_RESPONSE_INVALID"};
            activity = std::move(json);
            auto id = std::to_string(active.pid);
            auto exclusive = active.Exclusive();
            auto status = exclusive ? std::string("\"ready\"") : "\"waiting\",\"code\":\"HOST_HANDOVER_PENDING\"";
            auto* shutdown = yyjson_obj_get(value, "shutdown");
            return Publish("{\"status\":" + status + ",\"hosts\":[{\"role\":\"editor\",\"id\":" + Quote(id + ":" + active.created) +
                ",\"created\":" + Quote(active.created) + ",\"state\":\"ready\",\"process_id\":" + id +
                ",\"project\":" + Quote(project.parent_path().filename().u8string()) +
                "}],\"connection\":\"ready\",\"source\":{\"current\":true},\"host\":{\"verified\":true,\"exclusive\":" + (exclusive ? "true" : "false") + ",\"process_id\":" + id +
                "},\"dirty\":" + std::to_string(yyjson_arr_size(yyjson_obj_get(value, "dirty_packages"))) +
                ",\"activities\":" + std::to_string(yyjson_arr_size(yyjson_obj_get(value, "activities"))) +
                (yyjson_obj_size(shutdown) ? ",\"shutdown\":" + Encode(shutdown) : "") +
                ",\"pie\":" + Encode(yyjson_obj_get(value, "pie_active")));
        }

    public:
        struct Observation
        {
            std::string instance, world;
            Packages dirty, activities;
            Packages waiting;
            uint64_t generation = 0;
            bool pie = false, blocking = false;
        };

        Observation Observe(const std::string& expected = {})
        {
            std::lock_guard<std::mutex> guard(mutex);
            nextProbe = 0;
            try
            {
                snapshot = Probe();
                if (!active.Exclusive()) throw Rejection{"HOST_HANDOVER_PENDING"};
                auto doc = Parse(activity);
                auto* state = yyjson_doc_get_root(doc.get());
                Observation current;
                current.instance = Text(yyjson_obj_get(state, "host_instance"));
                current.generation = yyjson_get_uint(yyjson_obj_get(state, "pie_generation"));
                if (current.instance.empty() || (!expected.empty() && current.instance != expected))
                    throw Rejection{"HOST_IDENTITY_CHANGED"};
                current.world = PackageName(Text(yyjson_obj_get(state, "editor_world")));
                current.pie = yyjson_is_true(yyjson_obj_get(state, "pie_active")) || yyjson_arr_size(yyjson_obj_get(state, "worlds"));
                size_t i, n;
                yyjson_val* item;
                auto* dirty = yyjson_obj_get(state, "dirty_packages");
                yyjson_arr_foreach(dirty, i, n, item)
                {
                    if (!yyjson_is_str(item)) throw Rejection{"HOST_RESPONSE_INVALID"};
                    current.dirty.insert(Text(item));
                }
                auto* activities = yyjson_obj_get(state, "activities");
                yyjson_arr_foreach(activities, i, n, item)
                {
                    auto id = yyjson_is_str(item) ? Text(item) : Text(yyjson_obj_get(item, "id"));
                    if (id.empty()) throw Rejection{"HOST_RESPONSE_INVALID"};
                    current.activities.insert(id);
                    if (!yyjson_is_false(yyjson_obj_get(item, "blocking"))) current.blocking = true;
                    if (!yyjson_is_false(yyjson_obj_get(item, "blocking")) && !yyjson_is_false(yyjson_obj_get(item, "wait")))
                        current.waiting.insert(id);
                }
                return current;
            }
            catch (...)
            {
                channel.reset();
                throw;
            }
        }

        std::string Apply(const std::string& instance, const std::string& definition, const std::string& name, const std::string& wire)
        {
            std::lock_guard<std::mutex> guard(mutex);
            nextProbe = 0;
            auto doc = Parse(activity);
            if (!channel || !active.Exclusive() || instance.empty() ||
                Text(yyjson_obj_get(yyjson_doc_get_root(doc.get()), "host_instance")) != instance)
                throw Rejection{"HOST_IDENTITY_CHANGED"};
            try
            {
                return Invoke(definition, name, wire);
            }
            catch (...)
            {
                channel.reset();
                throw;
            }
        }

        Host(const wchar_t* path, std::string version, const std::string& key, const std::string& indexed) : project(path), source(std::move(version)), indexedHost(indexed)
        {
            if (project.empty()) return;
            project = fs::canonical(project);
            auto root = project.parent_path().native();
            auto length = LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, root.c_str(), -1, nullptr, 0, nullptr, nullptr, 0);
            if (length < 2) throw std::runtime_error("PROJECT_ROOT");
            std::wstring lower(length, 0);
            if (!LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, root.c_str(), -1, lower.data(), length, nullptr, nullptr, 0))
                throw std::runtime_error("PROJECT_ROOT");
            lower.pop_back();
            if (_wcsicmp(project.extension().c_str(), L".uproject") || Digest(fs::path(lower).u8string()).substr(0,16) != key)
                throw std::runtime_error("PROJECT_KEY");
        }

        fs::path Temporary() const { return project.parent_path() / L"Saved/temp/McpResults"; }

        HostIdentity Identity() const { return Discover(project); }

        std::string Shutdown()
        {
            auto current = Observe();
            if (current.pie || !current.activities.empty() || !current.dirty.empty()) throw Rejection{"HOST_BUSY"};
            auto identity = Identity();
            auto result = Apply(current.instance, "BBBMcpTaskToolset", "request_editor_shutdown",
                "{\"process_id\":" + std::to_string(identity.pid) + ",\"host_instance\":" + Quote(current.instance) + "}");
            auto evidence = Parse(result);
            auto* root = yyjson_doc_get_root(evidence.get());
            if (Text(yyjson_obj_get(root, "status")) != "shutdown_requested" ||
                yyjson_get_uint(yyjson_obj_get(root, "process_id")) != identity.pid ||
                Text(yyjson_obj_get(root, "host_instance")) != current.instance) throw Rejection{"SHUTDOWN_UNVERIFIED"};
            return "{\"status\":\"shutdown_requested\",\"process_id\":" + std::to_string(identity.pid) +
                ",\"next\":{\"tool\":\"inspect\",\"arguments\":{\"wait_seconds\":2}}}";
        }

        std::string Inspect()
        {
            std::unique_lock<std::mutex> guard(mutex, std::try_to_lock);
            if (!guard)
            {
                std::lock_guard<std::mutex> view(viewLock);
                if (!previous.empty()) return previous + ",\"stale\":true";
                return "{\"status\":\"connecting\",\"host\":{\"verified\":false},\"hosts\":[],\"stale\":true";
            }
            if (GetTickCount64() < nextProbe) return snapshot;
            try
            {
                snapshot = Probe();
            }
            catch (const Rejection& failure)
            {
                channel.reset();
                snapshot = Publish("{\"status\":\"offline\",\"connection\":\"offline\",\"host\":{\"verified\":false,"
                    "\"exclusive\":false,\"process_id\":null},\"hosts\":[],\"dirty\":0,\"activities\":0,\"pie\":false,\"code\":" + Quote(failure.code));
            }
            nextProbe = GetTickCount64() + 500;
            return snapshot;
        }

        std::string Read(const std::string& definition, const std::string& name, const std::string& arguments, const std::string& world, Payload* large)
        {
            std::lock_guard<std::mutex> guard(mutex);
            try
            {
                snapshot = Probe();
                auto status = Parse(snapshot + "}");
                if (world == "editor" && yyjson_is_true(yyjson_obj_get(yyjson_doc_get_root(status.get()), "pie")))
                    throw Rejection{"PIE_ACTIVE"};
                return Invoke(definition, name, arguments, large);
            }
            catch (...)
            {
                nextProbe = 0;
                channel.reset();
                throw;
            }
        }
    };
}
