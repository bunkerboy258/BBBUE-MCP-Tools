#pragma once

namespace
{
    /** 一个独立只读快照覆盖权限检查、完整性检查和分块输出。 */
    class ResultStream
    {
        std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)> db{nullptr, sqlite3_close_v2};
        std::unique_ptr<sqlite3_blob, decltype(&sqlite3_blob_close)> blob{nullptr, sqlite3_blob_close};
        int size = 0;
        int start = 0;
        static constexpr int Block = 32768;

        template <class Visitor>
        bool Read(Visitor visit)
        {
            char bytes[Block];
            for (int offset = start; offset < size;)
            {
                const int count = std::min(Block, size - offset);
                if (sqlite3_blob_read(blob.get(), bytes, count, offset) != SQLITE_OK || !visit(bytes, count)) return false;
                offset += count;
            }
            return true;
        }

    public:
        size_t encoded = 0;

        int Size() const { return size; }

        void Fetch(int offset, int count, char* output)
        {
            if (offset < 0 || count < 0 || count > size - offset ||
                sqlite3_blob_read(blob.get(), output, count, offset) != SQLITE_OK) throw Rejection{"RESULT_INTEGRITY"};
        }

        void Slice(int first, int end)
        {
            if (first < 0 || end <= first || end > size) throw Rejection{"RESULT_PATH"};
            if (first == start && end == size) return;
            start = first;
            size = end;
            encoded = end - first;
            if (!Read([&](char* data, int count)
            {
                for (int i = 0; i < count; ++i)
                    if (data[i] == '"' || data[i] == '\\') ++encoded;
                return true;
            })) throw Rejection{"RESULT_INTEGRITY"};
        }

        bool Open(const std::wstring& path, const std::string& owner, const std::string& batch, uint64_t step)
        {
            sqlite3* raw = nullptr;
            int status = sqlite3_open16(path.c_str(), &raw);
            db.reset(raw);
            if (status != SQLITE_OK || sqlite3_exec(raw, "PRAGMA query_only=ON;PRAGMA cache_size=-96;BEGIN", nullptr, nullptr, nullptr) != SQLITE_OK)
                throw std::runtime_error("RESULT_OPEN");
            Statement row(raw, OutputQuery("o.rowid,o.digest").c_str(), {owner, batch, std::to_string(step)});
            if (!row.Next()) return false;
            sqlite3_blob* handle = nullptr;
            status = sqlite3_blob_open(raw, "main", "outputs", "body", std::stoll(row.Value()), 0, &handle);
            blob.reset(handle);
            if (status != SQLITE_OK) throw std::runtime_error("RESULT_BODY");
            size = sqlite3_blob_bytes(handle);
            BCRYPT_HASH_HANDLE hashing = nullptr;
            if (BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &hashing, nullptr, 0, nullptr, 0, 0))
                throw std::runtime_error("RESULT_HASH");
            std::unique_ptr<void, decltype(&BCryptDestroyHash)> guard(hashing, BCryptDestroyHash);
            unsigned char digest[32];
            encoded = static_cast<size_t>(size);
            bool ok = Read([&](char* data, int count)
            {
                if (BCryptHashData(hashing, reinterpret_cast<PUCHAR>(data), static_cast<ULONG>(count), 0)) return false;
                for (int i = 0; i < count; ++i)
                {
                    if (static_cast<unsigned char>(data[i]) < 32) return false;
                    if (data[i] == '"' || data[i] == '\\') ++encoded;
                }
                return true;
            });
            if (!ok || BCryptFinishHash(hashing, digest, sizeof(digest), 0) || HexDigest(digest) != row.Value(1))
                throw Rejection{"RESULT_INTEGRITY"};
            return true;
        }

        template <class Sink>
        bool SendTo(Sink sink)
        {
            std::string out;
            out.reserve(Block * 2);
            return Read([&](char* data, int count)
            {
                out.clear();
                for (int i = 0; i < count; ++i)
                {
                    if (data[i] == '"' || data[i] == '\\') out += '\\';
                    out += data[i];
                }
                return sink(out);
            });
        }
    };
}
