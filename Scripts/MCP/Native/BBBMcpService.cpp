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
#include <unordered_set>

namespace
{
    using Json = std::unique_ptr<yyjson_doc, decltype(&yyjson_doc_free)>;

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

    /** 原生目录每次按工具主键读取，连接只持有少量数据库页。 */
    class Catalog
    {
        std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)> database{nullptr, sqlite3_close_v2};
    public:
        std::string project;
        std::string source;
        std::string version;
        std::string entries;

        explicit Catalog(const wchar_t* path)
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
                source.empty() || version.empty() || entries.empty())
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
    };

    struct Reply
    {
        int status;
        std::string body;
        std::string headers;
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

    void WriteReply(SOCKET socket, const Reply& reply)
    {
        std::string header = "HTTP/1.0 " + std::to_string(reply.status) + " " +
            (reply.status < 400 ? "OK" : "Error") + "\r\nContent-Type: application/json; charset=utf-8\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n" +
            reply.headers + "Content-Length: " + std::to_string(reply.body.size()) + "\r\n\r\n";
        if (reply.body.size() <= 65536)
        {
            header += reply.body;
            Send(socket, header);
            return;
        }
        if (Send(socket, header)) Send(socket, reply.body);
    }

    class Service
    {
        Catalog catalog;
        std::string local, localhost;
        std::mutex lock;
        std::unordered_set<std::string> sessions;
    public:
        std::atomic<unsigned> active{0};

        Service(const wchar_t* path, unsigned port) : catalog(path),
            local("127.0.0.1:" + std::to_string(port)), localhost("localhost:" + std::to_string(port)) {}

        Reply Dispatch(const Request& request)
        {
            if (request.host != local && request.host != localhost) return {403};
            if (request.method == "GET" && request.route == "/health")
            {
                return {200, "{\"service\":\"BBB-MCP-candidate\",\"protocol\":6,\"process_id\":" +
                    std::to_string(GetCurrentProcessId()) + ",\"projects\":[" + Quote(catalog.project) +
                    "],\"default\":" + Quote(catalog.project) + ",\"source_version\":" + Quote(catalog.source) + "}"};
            }
            if (request.route != "/mcp" && request.route != "/projects/" + catalog.project + "/mcp") return {403};
            if (request.method == "GET") return {405, "{\"error\":\"SSE_UNSUPPORTED\"}", "Allow: POST, DELETE\r\n"};
            if (request.method == "DELETE")
            {
                std::lock_guard<std::mutex> guard(lock);
                sessions.erase(request.session);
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
            if (method == "initialize")
            {
                if (yyjson_obj_size(yyjson_obj_get(params, "_meta")) != 0) return {503, "{\"error\":\"CANDIDATE_SESSION_RECOVERY_REQUIRED\"}"};
                auto session = Token();
                auto key = Token();
                {
                    std::lock_guard<std::mutex> guard(lock);
                    if (sessions.size() >= 1024) return {503};
                    sessions.insert(session);
                }
                return {200, prefix + "{\"protocolVersion\":\"2025-11-25\",\"capabilities\":{\"tools\":{}},"
                    "\"serverInfo\":{\"name\":\"BBB-MCP\",\"version\":\"6\"},\"_meta\":{\"bbb/client_key\":" + Quote(key) +
                    ",\"bbb/client_recovered\":false,\"bbb/catalog_version\":" + Quote(catalog.version) +
                    ",\"bbb/operator\":null,\"bbb/operator_recovery\":null}}}", "Mcp-Session-Id: " + session + "\r\n"};
            }
            {
                std::lock_guard<std::mutex> guard(lock);
                if (!sessions.count(request.session)) return {404, "{\"error\":\"SESSION_REQUIRED\"}"};
            }
            if (method == "ping") return {200, prefix + "{}}"};
            if (method == "notifications/initialized") return {202};
            if (method == "tools/list") return {200, prefix + "{\"tools\":" + catalog.entries + "}}"};
            if (method != "tools/call" || Text(yyjson_obj_get(params, "name")) != "describe_tool") return {503, "{\"error\":\"CANDIDATE_ROUTE_PENDING\"}"};
            auto* args = yyjson_obj_get(params, "arguments");
            auto tool = Text(yyjson_obj_get(args, "tool"));
            auto result = catalog.Read("SELECT description FROM tools WHERE id=?1", tool);
            bool missing = result.empty();
            if (missing)
            {
                result = "{\"status\":\"rejected\",\"code\":\"TOOL_UNKNOWN\",\"tool\":" + Quote(tool) +
                    ",\"next\":{\"tool\":\"find_tools\",\"arguments\":{\"query\":" + Quote(tool) + "}}}";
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
            return {200, prefix + "{\"content\":[{\"type\":\"text\",\"text\":" + Quote(result) + "}],\"isError\":" +
                (missing ? "true" : "false") + ",\"_meta\":{\"bbb/catalog_version\":" + Quote(catalog.version) + "}}}"};
        }

        void Handle(SOCKET raw)
        {
            Socket socket(raw);
            try
            {
                DWORD timeout = 5000;
                BOOL noDelay = TRUE;
                setsockopt(raw, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&noDelay), sizeof(noDelay));
                setsockopt(raw, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
                setsockopt(raw, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
                Request request;
                int status = ReadRequest(raw, request);
                WriteReply(raw, status == 200 ? Dispatch(request) : Reply(status));
            }
            catch (...)
            {
                WriteReply(raw, {500, "{\"error\":\"SERVICE_REQUEST_FAILED\"}"});
            }
            --active;
        }
    };
}

/** @return 隔离端口原生服务退出码 */
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    if (__argc != 5 || wcscmp(__wargv[1], L"--catalog") || wcscmp(__wargv[3], L"--port")) return 2;
    wchar_t* end = nullptr;
    unsigned long port = wcstoul(__wargv[4], &end, 10);
    if (!end || *end || port == 0 || port > 65535) return 2;
    try
    {
        Service service(__wargv[2], port);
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
        for (;;)
        {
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
                std::thread(&Service::Handle, &service, accepted).detach();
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
