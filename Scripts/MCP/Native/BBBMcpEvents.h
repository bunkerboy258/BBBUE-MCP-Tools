#pragma once
#include <deque>

namespace
{
    class Events
    {
        struct Row
        {
            uint64_t seq;
            std::string json;
        };
        const std::string project;
        const std::string epoch = Token().substr(0, 16);
        std::mutex lock;
        uint64_t cursor = 0;
        std::deque<Row> rows;

    public:
        explicit Events(std::string key) : project(std::move(key)) {}

        void Append(const std::string& name, const std::string& kind, const std::string& task = {},
                    const std::string& code = {}, const std::string& batch = {}, int64_t duration = -1)
        {
            SYSTEMTIME now{};
            GetSystemTime(&now);
            char stamp[40];
            sprintf_s(stamp, "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ", now.wYear, now.wMonth, now.wDay,
                now.wHour, now.wMinute, now.wSecond, now.wMilliseconds);
            std::string tool = name.size() <= 80 && name.find_first_not_of(
                "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:-") == std::string::npos ? name : "unknown";
            std::string value = "{\"at\":" + Quote(stamp) + ",\"project\":" + Quote(project) +
                ",\"source\":" + Quote(task == "面板调度" ? "panel" : "ai") +
                ",\"task\":" + Quote(task) + ",\"tool\":" + Quote(tool) + ",\"kind\":" + Quote(kind);
            if (!code.empty() && code.size() <= 48 && code.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") == std::string::npos)
                value += ",\"code\":" + Quote(code);
            if (!batch.empty()) value += ",\"batch\":" + Quote(batch);
            if (duration >= 0) value += ",\"duration_ms\":" + std::to_string(duration);
            std::lock_guard<std::mutex> guard(lock);
            ++cursor;
            value += ",\"seq\":" + std::to_string(cursor) + "}";
            rows.push_back({cursor, std::move(value)});
            if (rows.size() > 2000) rows.pop_front();
        }

        Reply Read(const std::string& route)
        {
            uint64_t limit = 100, after = 0;
            auto pos = route.find('?');
            bool seenLimit = false, seenAfter = false;
            while (pos != std::string::npos)
            {
                auto end = route.find('&', pos + 1);
                auto arg = route.substr(pos + 1, end - pos - 1);
                auto eq = arg.find('=');
                if (eq == std::string::npos) return {400};
                uint64_t n = 0;
                auto parsed = std::from_chars(arg.data() + eq + 1, arg.data() + arg.size(), n);
                if (parsed.ec != std::errc{} || parsed.ptr != arg.data() + arg.size()) return {400};
                if (arg.substr(0, eq) == "after" && !seenAfter)
                {
                    after = n;
                    seenAfter = true;
                }
                else if (arg.substr(0, eq) == "limit" && !seenLimit && n)
                {
                    limit = std::min<uint64_t>(500, n);
                    seenLimit = true;
                }
                else return {400};
                pos = end;
            }
            std::lock_guard<std::mutex> guard(lock);
            if (after > cursor) after = 0;
            bool gap = cursor - after > limit;
            auto count = std::min<uint64_t>({limit, cursor - after, rows.size()});
            std::string result = "{\"schema\":\"ue-mcp-events/v1\",\"epoch\":" + Quote(epoch) +
                ",\"cursor\":" + std::to_string(cursor) + ",\"gap\":" + (gap ? "true" : "false") + ",\"events\":[";
            for (size_t index = rows.size() - count; index < rows.size(); ++index)
            {
                if (index != rows.size() - count) result += ',';
                result += rows[index].json;
            }
            return {200, result + "]}"};
        }
    };
}
