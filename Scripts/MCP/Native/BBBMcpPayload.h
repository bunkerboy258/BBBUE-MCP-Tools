#pragma once
#include <filesystem>

namespace
{
    /** 大响应使用自动删除的临时文件，内存只保留当前数据块 */
    class Payload
    {
        std::filesystem::path directory;
        std::unique_ptr<void, decltype(&CloseHandle)> file{nullptr, CloseHandle};
        int length = 0;
        bool quoted = false, escape = false;

        void Write(const char* data, int bytes)
        {
            if (!bytes) return;
            if (!file)
            {
                std::filesystem::create_directories(directory);
                auto path = directory / (Token() + ".part");
                auto handle = CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE, 0, nullptr, CREATE_NEW,
                    FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
                if (handle == INVALID_HANDLE_VALUE) throw Rejection{"RESULT_TEMP_FAILED"};
                file.reset(handle);
            }
            DWORD count = 0;
            if (bytes > INT_MAX - length || !WriteFile(file.get(), data, bytes, &count, nullptr) || count != static_cast<DWORD>(bytes))
                throw Rejection{"RESULT_TEMP_FAILED"};
            length += bytes;
        }

        template<class Consumer>
        void Blocks(Consumer consume)
        {
            char buffer[32768];
            for (int offset = 0; offset < length;)
            {
                int n = std::min(length - offset, static_cast<int>(sizeof(buffer)));
                Fetch(offset, n, buffer);
                consume(buffer, n, offset);
                offset += n;
            }
        }

    public:
        explicit Payload(std::filesystem::path folder) : directory(std::move(folder)) {}
        int Size() const { return length; }

        void Fetch(int offset, int count, char* buffer)
        {
            LARGE_INTEGER position{};
            position.QuadPart = offset;
            DWORD bytes = 0;
            if (!SetFilePointerEx(file.get(), position, nullptr, FILE_BEGIN) || !ReadFile(file.get(), buffer, count, &bytes, nullptr)
                || bytes != static_cast<DWORD>(count)) throw Rejection{"RESULT_TEMP_FAILED"};
        }

        void Append(const char* data, size_t size)
        {
            char compact[16384];
            int used = 0;
            for (size_t i = 0; i < size; ++i)
            {
                char c = data[i];
                if (!quoted && (c == ' ' || c == '\t' || c == '\r' || c == '\n')) continue;
                if (escape) escape = false;
                else if (c == '\\' && quoted) escape = true;
                else if (c == '"') quoted = !quoted;
                compact[used++] = c;
                if (used == sizeof(compact))
                {
                    Write(compact, used);
                    used = 0;
                }
            }
            Write(compact, used);
        }

        void Extract(int begin, int end)
        {
            char first = 0;
            Fetch(begin, 1, &first);
            bool encoded = first == '"';
            if (encoded)
            {
                ++begin;
                --end;
            }
            Payload out(directory);
            char block[16384];
            for (int pos = begin; pos < end;)
            {
                int count = std::min(end - pos, static_cast<int>(sizeof(block)));
                Fetch(pos, count, block);
                if (!encoded) out.Append(block, count);
                else
                {
                    if (pos + count < end)
                    {
                        count -= 16;
                        while (count > 0 && (static_cast<unsigned char>(block[count]) & 192) == 128) --count;
                        for (int i = 0; i < count; ++i)
                        {
                            if (block[i] != '\\') continue;
                            if (block[i+1] != 'u')
                            {
                                if (++i == count) ++count;
                                continue;
                            }
                            unsigned int code = 0;
                            auto parsed = std::from_chars(block + i + 2, block + i + 6, code, 16);
                            if (parsed.ec != std::errc() || parsed.ptr != block + i + 6) throw Rejection{"HOST_RESPONSE_INVALID"};
                            int bytes = code >= 0xd800 && code < 0xdc00 ? 12 : 6;
                            count = std::max(count, i + bytes);
                            i += bytes - 1;
                        }
                    }
                    auto doc = Parse("\"" + std::string(block, count) + "\"");
                    auto* value = yyjson_doc_get_root(doc.get());
                    if (!yyjson_is_str(value)) throw Rejection{"HOST_RESPONSE_INVALID"};
                    out.Append(yyjson_get_str(value), yyjson_get_len(value));
                }
                pos += count;
            }
            if (!out.length || out.quoted || out.escape) throw Rejection{"HOST_RESPONSE_INVALID"};
            *this = std::move(out);
        }

        void Decode(uint64_t id)
        {
            ResultPage frame(*this, nullptr);
            if (frame.Scalar("id") != std::to_string(id)) throw Rejection{"HOST_RESPONSE_INVALID"};
            frame.Envelope();
            auto [start, end] = frame.Bounds();
            Extract(start,end);
            for (int depth = 0; depth < 4; ++depth)
            {
                ResultPage data(*this, nullptr);
                if (data.Unwrap())
                {
                    auto bounds = data.Bounds();
                    Extract(bounds.first, bounds.second);
                    continue;
                }
                auto error = data.Scalar("error");
                if (data.Scalar("success") == "false" || (!error.empty() && error != "null" && error != "false" && error != "\"\"" &&
                    error != "[]" && error != "{}" && error != "0") || data.Scalar("status") == "\"rejected\"")
                    throw Rejection{"UE_BUSINESS_FAILURE"};
                return;
            }
            throw Rejection{"HOST_RESPONSE_INVALID"};
        }

        std::string Hash()
        {
            BCRYPT_HASH_HANDLE handle = nullptr;
            if (BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &handle, nullptr, 0, nullptr, 0, 0)) throw Rejection{"RESULT_HASH"};
            std::unique_ptr<void, decltype(&BCryptDestroyHash)> guard(handle, BCryptDestroyHash);
            Blocks([&](char* data, int n, int)
            {
                if (BCryptHashData(handle, reinterpret_cast<PUCHAR>(data), n, 0)) throw Rejection{"RESULT_HASH"};
            });
            unsigned char digest[32];
            if (BCryptFinishHash(handle, digest, sizeof(digest), 0)) throw Rejection{"RESULT_HASH"};
            return HexDigest(digest);
        }

        void Store(sqlite3* db, const std::string& digest, const std::string& summary)
        {
            Statement(db, "INSERT OR IGNORE INTO outputs VALUES(?1,zeroblob(CAST(?2 AS INTEGER)),?3)",
                {digest, std::to_string(length), summary}).Next();
            if (!sqlite3_changes(db)) return;
            sqlite3_blob* raw = nullptr;
            if (sqlite3_blob_open(db, "main", "outputs", "body", sqlite3_last_insert_rowid(db), 1, &raw) != SQLITE_OK)
                throw Rejection{"RESULT_WRITE"};
            std::unique_ptr<sqlite3_blob, decltype(&sqlite3_blob_close)> blob(raw, sqlite3_blob_close);
            Blocks([&](char* data, int n, int offset)
            {
                if (sqlite3_blob_write(raw, data, n, offset) != SQLITE_OK) throw Rejection{"RESULT_WRITE"};
            });
        }
    };
}
