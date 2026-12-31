#pragma once

namespace
{
    bool Send(SOCKET socket, const std::string& bytes);

    /** 编辑器私有端口只接受本机 HTTP 请求，单次发送，失败交由批次处理 */
    class Loopback
    {
        SOCKET socketId = INVALID_SOCKET;
        unsigned port = 0;
        std::string buffered;
        uint64_t deadline = 0;
        static constexpr size_t Maximum = 536870912;

        static std::string Lower(std::string value)
        {
            for (auto& c : value) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            return value;
        }

        void Close()
        {
            if (socketId != INVALID_SOCKET) closesocket(socketId);
            socketId = INVALID_SOCKET;
            buffered.clear();
        }

        void Connect()
        {
            if (socketId != INVALID_SOCKET)
            {
                fd_set ready{};
                FD_SET(socketId, &ready);
                timeval immediate{};
                if (select(0, &ready, nullptr, nullptr, &immediate) == 0) return;
                Close();
            }
            socketId = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
            if (socketId == INVALID_SOCKET) throw Rejection{"HOST_CONNECT_FAILED"};
            BOOL enabled = TRUE;
            DWORD timeout = 5000;
            setsockopt(socketId, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&enabled), sizeof(enabled));
            setsockopt(socketId, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
            sockaddr_in addr{};
            addr.sin_family = AF_INET;
            addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            addr.sin_port = htons(static_cast<unsigned short>(port));
            if (connect(socketId, reinterpret_cast<sockaddr*>(&addr), sizeof(addr))) throw Rejection{"HOST_CONNECT_FAILED"};
        }

        bool Receive()
        {
            auto tick = GetTickCount64();
            if (tick >= deadline) throw Rejection{"HOST_RESPONSE_TIMEOUT"};
            DWORD timeout = static_cast<DWORD>(deadline - tick);
            if (setsockopt(socketId, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout)))
                throw Rejection{"HOST_RESPONSE_TIMEOUT"};
            char data[16384];
            auto got = recv(socketId, data, sizeof(data), 0);
            if (got < 0) throw Rejection{"HOST_RESPONSE_TIMEOUT"};
            if (!got) return false;
            buffered.append(data, got);
            return true;
        }

        std::string Line()
        {
            auto end = buffered.find("\r\n");
            while (end == std::string::npos)
            {
                if (buffered.size() > 16384 || !Receive()) throw Rejection{"HOST_RESPONSE_INVALID"};
                end = buffered.find("\r\n");
            }
            auto line = buffered.substr(0, end);
            buffered.erase(0, end + 2);
            return line;
        }

        static size_t Count(std::string_view text, int base)
        {
            size_t size = 0;
            auto parsed = std::from_chars(text.data(), text.data() + text.size(), size, base);
            if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size()) throw Rejection{"HOST_RESPONSE_INVALID"};
            if (size > Maximum) throw Rejection{"HOST_RESPONSE_TOO_LARGE"};
            return size;
        }

    public:
        void SetPort(unsigned number) { port = number; }
        Loopback() = default;
        Loopback(const Loopback&) = delete;
        Loopback& operator=(const Loopback&) = delete;
        ~Loopback() { Close(); }

        template<typename Consumer>
        void Post(const std::string& path, std::string& session, bool initialize, const std::string& payload, unsigned budget, Consumer consume)
        {
            Connect();
            auto headers = "POST " + path + " HTTP/1.1\r\nHost: 127.0.0.1:" + std::to_string(port) +
                "\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\n";
            if (!session.empty()) headers += "Mcp-Session-Id: " + session + "\r\nMCP-Protocol-Version: 2025-11-25\r\n";
            headers += "Content-Length: " + std::to_string(payload.size()) + "\r\n\r\n";
            if (!Send(socketId, headers + payload)) throw Rejection{"HOST_RESPONSE_TIMEOUT"};
            deadline = GetTickCount64() + budget;
            auto status = Line();
            if (status.size() < 12 || (status.compare(0, 9, "HTTP/1.1 ") && status.compare(0, 9, "HTTP/1.0 ")) ||
                status[9] != '2') throw Rejection{"HOST_RESPONSE_INVALID"};
            bool close = status[7] == '0', chunked = false, stream = false, fixed = false;
            size_t length = 0;
            for (unsigned n = 0; ; ++n)
            {
                if (n == 96) throw Rejection{"HOST_RESPONSE_INVALID"};
                auto line = Line();
                if (line.empty()) break;
                auto colon = line.find(':');
                if (!colon || colon == std::string::npos) throw Rejection{"HOST_RESPONSE_INVALID"};
                auto name = Lower(line.substr(0, colon));
                auto pos = line.find_first_not_of(" \t", colon + 1);
                auto value = pos == std::string::npos ? std::string() : line.substr(pos);
                if (name == "connection") close = Lower(value) == "close";
                if (name == "content-type") stream = Lower(value).rfind("text/event-stream", 0) == 0;
                if (name == "content-length")
                {
                    if (fixed) throw Rejection{"HOST_RESPONSE_INVALID"};
                    fixed = true;
                    length = Count(value, 10);
                }
                if (name == "transfer-encoding")
                {
                    if (Lower(value) != "chunked") throw Rejection{"HOST_RESPONSE_INVALID"};
                    chunked = true;
                }
                if (initialize && name == "mcp-session-id")
                {
                    if (value.size() > 512 || value.find_first_of("\r\n") != std::string::npos)
                        throw Rejection{"HOST_RESPONSE_INVALID"};
                    session = value;
                }
            }
            if (chunked && fixed) throw Rejection{"HOST_RESPONSE_INVALID"};
            if (status.substr(9, 3) == "204") fixed = true;
            size_t total = 0;
            for (;;)
            {
                if (chunked)
                {
                    auto line = Line();
                    length = Count(line.substr(0, line.find(';')), 16);
                    if (!length)
                    {
                        if (!Line().empty()) throw Rejection{"HOST_RESPONSE_INVALID"};
                        break;
                    }
                }
                while (length || (!chunked && !fixed))
                {
                    if (buffered.empty() && !Receive())
                    {
                        if (length) throw Rejection{"HOST_RESPONSE_INVALID"};
                        Close();
                        return;
                    }
                    auto bytes = (fixed || chunked) ? std::min(length, buffered.size()) : buffered.size();
                    total += bytes;
                    if (total > Maximum) throw Rejection{"HOST_RESPONSE_TOO_LARGE"};
                    if (consume(buffered.data(), bytes, stream))
                    {
                        Close();
                        return;
                    }
                    buffered.erase(0, bytes);
                    if (fixed || chunked) length -= bytes;
                }
                if (!chunked) break;
                if (!Line().empty()) throw Rejection{"HOST_RESPONSE_INVALID"};
            }
            if (close || !buffered.empty()) Close();
        }
    };
}
