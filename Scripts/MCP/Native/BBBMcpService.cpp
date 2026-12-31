#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <windows.h>
#include <bcrypt.h>
#include <winsqlite/winsqlite3.h>
#include "ThirdParty/yyjson/yyjson.h"
#include <algorithm>
#include <atomic>
#include <charconv>
#include <cctype>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <chrono>
#include <vector>

namespace
{
    using Json = std::unique_ptr<yyjson_doc, decltype(&yyjson_doc_free)>;

    Json Parse(const std::string& text)
    {
        return Json(yyjson_read(text.data(), text.size(), 0), yyjson_doc_free);
    }

    std::string Text(yyjson_val* value)
    {
        if (!yyjson_is_str(value))
        {
            return {};
        }
        return {yyjson_get_str(value), yyjson_get_len(value)};
    }

    std::string Encode(yyjson_val* value)
    {
        std::unique_ptr<char, decltype(&free)> bytes(yyjson_val_write(value, 0, nullptr), free);
        if (!bytes)
        {
            throw std::runtime_error("JSON_ENCODING");
        }
        return bytes.get();
    }

    std::string Quote(const std::string& text)
    {
        std::unique_ptr<yyjson_mut_doc, decltype(&yyjson_mut_doc_free)> doc(yyjson_mut_doc_new(nullptr), yyjson_mut_doc_free);
        if (!doc)
        {
            throw std::bad_alloc();
        }
        auto* value = yyjson_mut_strn(doc.get(), text.data(), text.size());
        if (!value)
        {
            throw std::bad_alloc();
        }
        std::unique_ptr<char, decltype(&free)> bytes(yyjson_mut_val_write(value, 0, nullptr), free);
        if (!bytes)
        {
            throw std::bad_alloc();
        }
        return bytes.get();
    }

    std::string Token()
    {
        unsigned char bytes[24];
        if (BCryptGenRandom(nullptr, bytes, sizeof(bytes), BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0)
        {
            throw std::runtime_error("RANDOM_SOURCE");
        }
        constexpr char digits[] = "0123456789abcdef";
        std::string text;
        text.reserve(sizeof(bytes) * 2);
        for (auto byte : bytes)
        {
            text.push_back(digits[byte >> 4]);
            text.push_back(digits[byte & 15]);
        }
        return text;
    }

}

#include "BBBMcpSession.h"
#include "BBBMcpOperators.h"
#include "BBBMcpResultPage.h"
#include "BBBMcpHost.h"
#include "BBBMcpDialogs.h"

namespace
{
    /** 原生目录每次按工具主键读取，连接只持有少量数据库页。 */
    class Catalog
    {
        std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)> database{nullptr, sqlite3_close_v2};
    public:
        std::string project;
        std::string source;
        std::string version;
        std::string entries;

        Catalog(const wchar_t* path, const std::string& key, const std::string& expected)
        {
            int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, -1, nullptr, 0, nullptr, nullptr);
            if (size < 2)
            {
                throw std::runtime_error("CATALOG_PATH");
            }
            std::string utf8(size, '\0');
            WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path, -1, utf8.data(), size, nullptr, nullptr);
            sqlite3* raw = nullptr;
            int status = sqlite3_open_v2(utf8.c_str(), &raw, SQLITE_OPEN_READONLY | SQLITE_OPEN_FULLMUTEX, nullptr);
            database.reset(raw);
            if (status != SQLITE_OK || sqlite3_exec(raw, "PRAGMA cache_size=-128", nullptr, nullptr, nullptr) != SQLITE_OK)
            {
                throw std::runtime_error("CATALOG_OPEN");
            }
            constexpr char metadata[] = "SELECT value FROM metadata WHERE name=?1";
            project = Read(metadata, "project");
            source = Read(metadata, "source");
            version = Read(metadata, "version");
            entries = Read(metadata, "public");
            if (project.size() != 16 || project.find_first_not_of("0123456789abcdef") != std::string::npos ||
                source != expected || project != key || version.empty() || entries.empty())
            {
                throw std::runtime_error("CATALOG_METADATA");
            }
        }

        std::string Read(const char* sql, const std::string& key)
        {
            sqlite3_stmt* raw = nullptr;
            auto status = sqlite3_prepare_v2(database.get(), sql, -1, &raw, nullptr);
            std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> stmt(raw, sqlite3_finalize);
            if (status != SQLITE_OK || sqlite3_bind_text(raw, 1, key.data(), static_cast<int>(key.size()), SQLITE_TRANSIENT) != SQLITE_OK)
            {
                throw std::runtime_error("CATALOG_QUERY");
            }
            status = sqlite3_step(raw);
            if (status == SQLITE_DONE)
            {
                return {};
            }
            if (status != SQLITE_ROW || sqlite3_column_type(raw, 0) != SQLITE_TEXT)
            {
                throw std::runtime_error("CATALOG_VALUE");
            }
            const auto* value = sqlite3_column_text(raw, 0);
            if (!value)
            {
                throw std::bad_alloc();
            }
            return {reinterpret_cast<const char*>(value), static_cast<size_t>(sqlite3_column_bytes(raw, 0))};
        }

        std::string Find(const std::string& query, int limit)
        {
            auto direct = Read("SELECT description FROM tools WHERE id=?1", query);
            if (!direct.empty()) return "[" + direct + "]";
            auto route = Read("SELECT value FROM intents WHERE instr(lower(?1),phrase)>0 ORDER BY length(phrase) DESC LIMIT 1", query);
            if (!route.empty()) return "[" + route + "]";
            std::string words;
            for (unsigned char ch : query)
            {
                if (ch < 128 && (std::isalnum(ch) || ch == '_' || ch == '.')) words += static_cast<char>(std::tolower(ch));
                else if (!words.empty() && words.back() != ' ') words += ' ';
            }
            words += ' ';
            constexpr char sql[] =
                "WITH RECURSIVE tokens(word,rest) AS (SELECT '',?3 UNION ALL "
                "SELECT substr(rest,1,instr(rest,' ')-1),substr(rest,instr(rest,' ')+1) FROM tokens WHERE rest!=''), "
                "hits AS (SELECT id, sum(weight) AS score FROM terms "
                "WHERE term IN (SELECT term FROM vocabulary WHERE instr(?1,term)>0 UNION SELECT word FROM tokens) "
                "GROUP BY id ORDER BY score DESC,id LIMIT ?2) "
                "SELECT description FROM hits JOIN tools USING(id) ORDER BY score DESC,id";
            sqlite3_stmt* raw = nullptr;
            auto status = sqlite3_prepare_v2(database.get(), sql, -1, &raw, nullptr);
            std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> stmt(raw, sqlite3_finalize);
            if (status != SQLITE_OK || sqlite3_bind_text(raw, 1, query.data(), static_cast<int>(query.size()), SQLITE_TRANSIENT) != SQLITE_OK ||
                sqlite3_bind_int(raw, 2, limit) != SQLITE_OK ||
                sqlite3_bind_text(raw, 3, words.data(), static_cast<int>(words.size()), SQLITE_TRANSIENT) != SQLITE_OK)
                throw std::runtime_error("CATALOG_SEARCH");
            std::string result = "[";
            while ((status = sqlite3_step(raw)) == SQLITE_ROW)
            {
                const auto* text = reinterpret_cast<const char*>(sqlite3_column_text(raw, 0));
                if (!text) throw std::bad_alloc();
                if (result.size() == 1)
                {
                    result += text;
                    continue;
                }
                Json doc(yyjson_read(text, strlen(text), 0), yyjson_doc_free);
                auto* item = yyjson_doc_get_root(doc.get());
                result += ",{\"id\":" + Encode(yyjson_obj_get(item, "id")) + ",\"summary\":" +
                    Encode(yyjson_obj_get(item, "summary")) + ",\"access\":" + Encode(yyjson_obj_get(item, "access")) + "}";
            }
            if (status != SQLITE_DONE) throw std::runtime_error("CATALOG_SEARCH");
            return result + "]";
        }
    };

    struct Socket
    {
        SOCKET value;
        explicit Socket(SOCKET socket) : value(socket) {}
        Socket(const Socket&) = delete;
        Socket& operator=(const Socket&) = delete;
        ~Socket() { closesocket(value); }
    };

    struct Request
    {
        std::string method, route, host, session, body;
        bool reuse = false;
    };

    struct Reply
    {
        int status;
        std::string body;
        std::string headers;
        std::string suffix;
        std::unique_ptr<ResultStream> stream;
        Reply(int code, std::string content = {}, std::string extra = {})
            : status(code), body(std::move(content)), headers(std::move(extra)) {}
    };

    int ReadRequest(SOCKET socket, Request& request)
    {
        char block[4096];
        std::string data;
        auto end = std::string::npos;
        while ((end = data.find("\r\n\r\n")) == std::string::npos)
        {
            int size = recv(socket, block, sizeof(block), 0);
            if (size <= 0 && data.empty()) return 0;
            if (size <= 0 || data.size() + size > 65536)
            {
                return 400;
            }
            data.append(block, size);
        }
        size_t line = data.find("\r\n");
        auto first = data.substr(0, line);
        auto a = first.find(' ');
        auto b = first.rfind(' ');
        if (a == std::string::npos || a == b || (first.substr(b + 1) != "HTTP/1.0" && first.substr(b + 1) != "HTTP/1.1"))
        {
            return 400;
        }
        request.method = first.substr(0, a);
        request.reuse = first.substr(b + 1) == "HTTP/1.1";
        request.route = first.substr(a + 1, b - a - 1);
        size_t length = 0;
        bool hasLength = false;
        bool hasHost = false;
        for (size_t at = line + 2; at < end; at = line + 2)
        {
            line = data.find("\r\n", at);
            auto colon = data.find(':', at);
            if (colon == std::string::npos || colon >= line || colon == at)
            {
                return 400;
            }
            auto key = data.substr(at, colon - at);
            std::transform(key.begin(), key.end(), key.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            size_t start = data.find_first_not_of(" \t", colon + 1);
            auto value = data.substr(start, line - start);
            value.erase(value.find_last_not_of(" \t") + 1);
            if (key == "connection" && _stricmp(value.c_str(), "keep-alive") != 0) request.reuse = false;
            if (key == "origin" || key == "transfer-encoding")
            {
                return 403;
            }
            if (key == "host")
            {
                if (hasHost) return 400;
                hasHost = true;
                request.host = value;
            }
            if (key == "mcp-session-id") request.session = value;
            if (key == "content-length")
            {
                auto parsed = std::from_chars(value.data(), value.data() + value.size(), length);
                if (hasLength || parsed.ec != std::errc{} || parsed.ptr != value.data() + value.size()) return 400;
                hasLength = true;
                if (length > 1048576) return 413;
            }
        }
        request.body = data.substr(end + 4);
        if (request.body.size() > length) return 400;
        while (request.body.size() < length)
        {
            auto left = std::min(length - request.body.size(), sizeof(block));
            int size = recv(socket, block, static_cast<int>(left), 0);
            if (size <= 0) return 400;
            request.body.append(block, size);
        }
        return 200;
    }

    bool Send(SOCKET socket, const std::string& bytes)
    {
        size_t offset = 0;
        while (offset < bytes.size())
        {
            int count = send(socket, bytes.data() + offset, static_cast<int>(bytes.size() - offset), 0);
            if (count <= 0) return false;
            offset += count;
        }
        return true;
    }

    bool WriteReply(SOCKET socket, const Reply& reply, bool reuse = false)
    {
        std::string header = "HTTP/1.1 " + std::to_string(reply.status) + " " +
            (reply.status < 400 ? "OK" : "Error") + "\r\nContent-Type: application/json; charset=utf-8\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: " +
            (reuse ? "keep-alive\r\n" : "close\r\n") +
            reply.headers + "Content-Length: " + std::to_string(reply.body.size() + reply.suffix.size() +
                (reply.stream ? reply.stream->encoded : 0)) + "\r\n\r\n";
        if (reply.stream)
        {
            return Send(socket, header + reply.body) &&
                reply.stream->SendTo([&](const std::string& block) { return Send(socket, block); }) && Send(socket, reply.suffix);
        }
        if (reply.body.size() <= 65536)
        {
            header += reply.body;
            return Send(socket, header);
        }
        return Send(socket, header) && Send(socket, reply.body);
    }

}

#include "BBBMcpEvents.h"
#include "BBBMcpScheduler.h"

namespace
{
    class Service
    {
        Catalog catalog;
        std::mutex lock;
        State state;
        Host host;
        Operators operators{state};
        Events journal{catalog.project};
        Scheduler scheduler{state, catalog, host, journal};
        struct Session { std::string owner; uint64_t used; };
        std::unordered_map<std::string, Session> sessions;
    public:
        Service(const wchar_t* path, const wchar_t* statePath, const wchar_t* projectPath,
            const std::string& key, const std::string& version, const std::string& indexed) : catalog(path, key, version),
            state(statePath, catalog.project), host(projectPath, catalog.source, catalog.project, indexed) {}

        bool Idle() { return scheduler.Idle(); }

        Reply Dispatch(const Request& request)
        {
            auto route = request.route.substr(0, request.route.find('?'));
            if (request.method == "GET" && (route == "/events" || route == "/projects/" + catalog.project + "/events"))
                return journal.Read(request.route);
            if (request.route != "/mcp" && request.route != "/projects/" + catalog.project + "/mcp") return {403};
            if (request.method == "GET") return {405, "{\"error\":\"SSE_UNSUPPORTED\"}", "Allow: POST, DELETE\r\n"};
            if (request.method == "DELETE")
            {
                std::lock_guard<std::mutex> guard(lock);
                auto session = sessions.find(request.session);
                if (session == sessions.end()) return {204};
                auto owner = session->second.owner;
                sessions.erase(session);
                if (std::none_of(sessions.begin(), sessions.end(), [&](const auto& item) { return item.second.owner == owner; })
                    && operators.Current(owner) != "null") operators.Manage(owner, "finish", nullptr);
                return {204};
            }
            if (request.method != "POST") return {405};
            Json doc(yyjson_read(request.body.data(), request.body.size(), 0), yyjson_doc_free);
            auto* root = yyjson_doc_get_root(doc.get());
            if (!yyjson_is_obj(root) || Text(yyjson_obj_get(root, "jsonrpc")) != "2.0") return {400};
            auto method = Text(yyjson_obj_get(root, "method"));
            auto* id = yyjson_obj_get(root, "id");
            auto prefix = "{\"jsonrpc\":\"2.0\",\"id\":" + (id ? Encode(id) : "null") + ",\"result\":";
            auto* params = yyjson_obj_get(root, "params");
            auto name = Text(yyjson_obj_get(params, "name"));
            auto started = GetTickCount64();
            bool event = false;
            std::string task;
            auto answer = [&](const std::string& value, bool error = false) -> Reply
            {
                if (event) journal.Append(name, error ? "error" : "complete", task, {}, {}, GetTickCount64() - started);
                return {200, prefix + "{\"content\":[{\"type\":\"text\",\"text\":" + Quote(value) + "}],\"isError\":" +
                    (error ? "true" : "false") + ",\"_meta\":{\"bbb/catalog_version\":" + Quote(catalog.version) + "}}}"};
            };
            try
            {
            if (method == "initialize")
            {
                auto* meta = yyjson_obj_get(params, "_meta");
                auto* registration = yyjson_obj_get(meta, "bbb/operator");
                if (registration && (!yyjson_is_obj(registration) || yyjson_obj_get(registration, "operator") ||
                    !yyjson_is_str(yyjson_obj_get(registration, "task")))) throw Rejection{"OPERATOR_TASK_INVALID"};
                auto session = Token();
                auto* supplied = yyjson_obj_get(meta, "bbb/client_key");
                auto key = supplied ? Text(supplied) : Token();
                if (key.size() < 32 || key.size() > 128 ||
                    key.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") != std::string::npos) return {400};
                auto owner = Digest(key);
                bool recovered;
                std::string member = "null", recovery = "null";
                {
                    std::lock_guard<std::mutex> guard(lock);
                    if (sessions.size() > 128)
                    {
                        for (auto it = sessions.begin(); it != sessions.end();)
                            if (started > it->second.used + 3600000) it = sessions.erase(it);
                            else ++it;
                    }
                    if (sessions.size() >= 1024) return {503};
                    recovered = state.Connect(owner);
                    try
                    {
                        member = registration ? operators.Manage(owner, "join", registration) : operators.Current(owner);
                    }
                    catch (const Rejection& reason)
                    {
                        if (reason.code != "OPERATOR_DRAINING" || !recovered) throw;
                        recovery = operators.Recovery(owner);
                    }
                    sessions.emplace(session, Session{owner,started});
                }
                return {200, prefix + "{\"protocolVersion\":\"2025-11-25\",\"capabilities\":{\"tools\":{}},"
                    "\"serverInfo\":{\"name\":\"BBB-MCP\",\"version\":\"7\"},\"_meta\":{\"bbb/client_key\":" + Quote(key) +
                    ",\"bbb/client_recovered\":" + (recovered ? "true" : "false") + ",\"bbb/catalog_version\":" + Quote(catalog.version) +
                    ",\"bbb/operator\":" + member + ",\"bbb/operator_recovery\":" + recovery + "}}}", "Mcp-Session-Id: " + session + "\r\n"};
            }
            std::string owner;
            {
                std::lock_guard<std::mutex> guard(lock);
                auto it = sessions.find(request.session);
                if (it == sessions.end()) return {404, "{\"error\":\"SESSION_REQUIRED\"}"};
                it->second.used = started;
                owner = it->second.owner;
            }
            if (method == "ping") return {200, prefix + "{}}"};
            if (method == "notifications/initialized") return {202};
            if (method == "tools/list") return {200, prefix + "{\"tools\":" + catalog.entries + "}}"};
            if (method != "tools/call") return {400};
            auto* args = yyjson_obj_get(params, "arguments");
            if (!yyjson_is_obj(args)) throw Rejection{"ARGUMENT_INVALID"};
            if (name == "find" || name == "control" || name == "run" || name == "inspect")
            {
                task = operators.Task(owner);
                event = name != "inspect" || !task.empty();
                if (event) journal.Append(name, "start", task);
            }
            if (name == "control" || name == "run")
            {
                auto action = Text(yyjson_obj_get(args, "action"));
                auto key = Text(yyjson_obj_get(yyjson_obj_get(params, "_meta"), "bbb/request_id"));
                if (key.empty()) key = request.session + ":" + (id ? Encode(id) : "null");
                if (key.size() > 256) throw Rejection{"REQUEST_ID_INVALID"};
                if (name == "run")
                {
                    auto replay = scheduler.Replay(owner, args, key);
                    if (!replay.empty()) return answer(replay);
                    auto* purpose = yyjson_obj_get(args, "task");
                    if (task.empty() || purpose)
                    {
                        if (!purpose)
                        {
                            auto label = Text(yyjson_obj_get(args, "tool"));
                            if (label.empty()) label = Text(yyjson_obj_get(args, "workflow"));
                            if (label.empty()) label = Text(yyjson_obj_get(yyjson_arr_get_first(yyjson_obj_get(args, "operations")), "tool"));
                            label = label.substr(label.rfind('.') + 1, 20);
                            if (label.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") != std::string::npos || label.empty())
                                throw Rejection{"OPERATOR_TASK_REQUIRED"};
                            task = label;
                        }
                        else task = Text(purpose);
                        auto registration = Parse("{\"task\":" + Quote(task) + "}");
                        operators.Manage(owner, "join", yyjson_doc_get_root(registration.get()));
                    }
                    return answer(scheduler.Run(owner, args, key));
                }
                if (action == "recover" || action == "cancel" || action == "close" || action == "cancel_blocker")
                    return answer(scheduler.Control(owner, action, args, key));
                if (action == "shutdown_host" || action == "terminate_host" || action == "inspect_dialog" || action == "respond_dialog")
                    return answer(scheduler.HostControl(owner, action, args, key));
                return answer(operators.Manage(owner, action, args, key));
            }
            if (name == "inspect" && yyjson_obj_get(args, "batch"))
            {
                auto* after = yyjson_obj_get(args, "after_revision");
                return answer(scheduler.Inspect(owner, Text(yyjson_obj_get(args,"batch")),
                    std::clamp(yyjson_get_num(yyjson_obj_get(args,"wait_seconds")), 0.0, 60.0), after ? yyjson_get_sint(after) : -1));
            }
            if (name == "inspect" && !yyjson_obj_get(args, "result") && !yyjson_obj_get(args, "batch"))
            {
                return answer(scheduler.Overview(owner, args, operators));
            }
            if (name == "inspect" && yyjson_obj_get(args, "result"))
            {
                auto batch = Text(yyjson_obj_get(args, "result"));
                auto view = Text(yyjson_obj_get(args, "view"));
                auto* step = yyjson_obj_get(args, "step");
                if (view.empty()) view = "items";
                if (batch.empty() || (step && (!yyjson_is_uint(step) || yyjson_get_uint(step) > INT_MAX)))
                    throw Rejection{"ARGUMENT_INVALID"};
                const auto index = step ? yyjson_get_uint(step) : 0;
                auto* path = yyjson_obj_get(args, "path");
                if (view != "summary" || path)
                {
                    Reply output(200);
                    output.stream = state.Stream(owner, batch, index);
                    if (output.stream)
                    {
                        ResultPage selection(*output.stream, path);
                        if (view != "full") return answer(selection.Page(view, args));
                        selection.Select();
                        output.body = prefix + "{\"content\":[{\"type\":\"text\",\"text\":\"{\\\"value\\\":";
                        output.suffix = "}\"}],\"isError\":false,\"_meta\":{\"bbb/catalog_version\":" + Quote(catalog.version) + "}}}";
                        if (event) journal.Append(name, "complete", task, {}, {}, GetTickCount64() - started);
                        return output;
                    }
                }
                auto data = view == "summary" ? state.Result(owner, batch, index) : std::string();
                bool missing = data.empty();
                if (missing) data = "{\"status\":\"rejected\",\"code\":\"RESULT_UNAVAILABLE\",\"next\":null}";
                return answer(data, missing);
            }
            if (name != "find") throw Rejection{"TOOL_UNKNOWN"};
            auto tool = Text(yyjson_obj_get(args, "tool"));
            auto query = Text(yyjson_obj_get(args, "query"));
            auto* limit = yyjson_obj_get(args, "limit");
            if (query.empty() == tool.empty() || query.size() > 2048 || (limit &&
                (!yyjson_is_uint(limit) || yyjson_get_uint(limit) < 1 || yyjson_get_uint(limit) > 3 || query.empty()))) return {400};
            auto result = query.empty() ? catalog.Read("SELECT description FROM tools WHERE id=?1", tool)
                : catalog.Find(query, limit ? static_cast<int>(yyjson_get_uint(limit)) : 3);
            bool missing = result.empty();
            if (missing)
            {
                result = "{\"status\":\"rejected\",\"code\":\"TOOL_UNKNOWN\",\"tool\":" + Quote(tool) +
                    ",\"next\":{\"tool\":\"find\",\"arguments\":{\"query\":" + Quote(tool) + "}}}";
            }
            else
            {
                Json descriptor(yyjson_read(result.data(), result.size(), 0), yyjson_doc_free);
                if (yyjson_obj_get(yyjson_doc_get_root(descriptor.get()), "id"))
                {
                    result.pop_back();
                    result += ",\"catalog\":{\"version\":" + Quote(catalog.version) + ",\"state\":\"cached\"}}";
                }
            }
            return answer(result, missing);
            }
            catch (const Rejection& reason)
            {
                if (event) journal.Append(name, "blocked", task, reason.code, {}, GetTickCount64() - started);
                event = false;
                auto next = std::string("null");
                if (reason.code == "EDITOR_DIALOG_OPEN") next = "{\"tool\":\"control\",\"arguments\":{\"action\":\"inspect_dialog\"}}";
                if (!reason.tool.empty()) next = "{\"tool\":\"find\",\"arguments\":{\"tool\":" + Quote(reason.tool) + "}}";
                auto needs = reason.field.empty() ? "" : ",\"needs\":[{\"path\":" + Quote(reason.field) +
                    ",\"rule\":" + Quote(reason.rule) + "}]";
                return answer("{\"status\":\"rejected\",\"code\":" + Quote(reason.code) + needs + ",\"next\":" + next + "}", true);
            }
        }
    };
}

#include "BBBMcpRouter.h"

namespace
{
    void Router::Handle(SOCKET raw)
    {
        Socket socket(raw);
        try
        {
            DWORD timeout = 5000;
            BOOL noDelay = TRUE;
            setsockopt(raw, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&noDelay), sizeof(noDelay));
            setsockopt(raw, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
            setsockopt(raw, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
            for (unsigned count = 0; count < 1024; ++count)
            {
                Request request;
                int status = ReadRequest(raw, request);
                if (!status) break;
                Reply reply = status == 200 ? Dispatch(request) : Reply(status);
                bool reuse = request.reuse && reply.status < 400 && request.method != "DELETE" && count < 1023 && active.load() < 28;
                if (!WriteReply(raw, reply, reuse) || !reuse) break;
            }
        }
        catch (...)
        {
            WriteReply(raw, {500, "{\"error\":\"SERVICE_REQUEST_FAILED\"}"});
        }
        --active;
    }
}

/** @return 本机原生服务退出码 */
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    if (__argc != 5 || wcscmp(__wargv[1], L"--manifest") || wcscmp(__wargv[3], L"--port")) return 2;
    wchar_t* end = nullptr;
    unsigned long port = wcstoul(__wargv[4], &end, 10);
    if (!end || *end || port == 0 || port > 65535) return 2;
    try
    {
        WSADATA data{};
        if (WSAStartup(MAKEWORD(2, 2), &data)) return 3;
        Socket listener(socket(AF_INET, SOCK_STREAM, IPPROTO_TCP));
        BOOL exclusive = TRUE;
        if (setsockopt(listener.value, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive), sizeof(exclusive))) return 3;
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(static_cast<unsigned short>(port));
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (bind(listener.value, reinterpret_cast<sockaddr*>(&address), sizeof(address)) || listen(listener.value, 32)) return 3;
        Router service(__wargv[2], port);
        std::wstring signal = L"Local\\BBBMcpStop_" + std::to_wstring(GetCurrentProcessId());
        std::unique_ptr<void,decltype(&CloseHandle)> stop(CreateEventW(nullptr, FALSE, FALSE, signal.c_str()), CloseHandle);
        if (!stop || GetLastError() == ERROR_ALREADY_EXISTS) return 4;
        for (;;)
        {
            if (WaitForSingleObject(stop.get(), 0) == WAIT_OBJECT_0 && service.Idle()) return 0;
            fd_set reads;
            FD_ZERO(&reads);
            FD_SET(listener.value, &reads);
            timeval timeout{0, 500000};
            int ready = select(0, &reads, nullptr, nullptr, &timeout);
            if (ready < 0) return 3;
            if (!ready) continue;
            SOCKET accepted = accept(listener.value, nullptr, nullptr);
            if (accepted == INVALID_SOCKET) return 3;
            if (service.active.fetch_add(1) >= 32)
            {
                --service.active;
                Socket client(accepted);
                WriteReply(accepted, {503, {}, "Retry-After: 1\r\n"});
                continue;
            }
            try
            {
                std::thread(&Router::Handle, &service, accepted).detach();
            }
            catch (...)
            {
                --service.active;
                closesocket(accepted);
            }
        }
    }
    catch (...)
    {
        return 4;
    }
}
