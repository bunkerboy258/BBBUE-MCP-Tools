#pragma once

namespace
{
    struct Rejection
    {
        std::string code;
        std::string recovery{};
        bool rejected = false;
        std::string field{}, rule{}, tool{};
    };

    std::string HexDigest(const unsigned char (&hash)[32])
    {
        constexpr char hex[] = "0123456789abcdef";
        std::string value;
        for (auto byte : hash)
        {
            value += hex[byte >> 4];
            value += hex[byte & 15];
        }
        return value;
    }

    std::string Digest(std::string_view data)
    {
        if (data.size() > MAXDWORD) throw std::length_error("DIGEST_SIZE");
        unsigned char hash[32];
        if (BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0,
            reinterpret_cast<PUCHAR>(const_cast<char*>(data.data())), static_cast<ULONG>(data.size()), hash, sizeof(hash)))
            throw std::runtime_error("DIGEST_FAILED");
        return HexDigest(hash);
    }

    std::string OutputQuery(const char* fields)
    {
        std::string sql = "SELECT ";
        sql += fields;
        sql += " FROM output_links l JOIN outputs o USING(digest) WHERE l.owner=?1 AND l.step=CAST(?3 AS INTEGER) "
               "AND ((l.kind='jobs' AND l.identity=?2) OR (l.kind='requests' AND l.identity IN "
               "(SELECT b.identity FROM request_batches b JOIN requests r USING(owner,identity) "
               "WHERE b.owner=?1 AND b.batch=?2 AND r.finished>=strftime('%s','now')-3600))) LIMIT 1";
        return sql;
    }
    class Statement
    {
        std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> stmt{nullptr, sqlite3_finalize};
    public:
        Statement(sqlite3* db, const char* sql, std::initializer_list<std::string_view> args)
        {
            sqlite3_stmt* raw = nullptr;
            int status = sqlite3_prepare_v2(db, sql, -1, &raw, nullptr);
            stmt.reset(raw);
            if (status != SQLITE_OK) throw std::runtime_error("STATE_PREPARE");
            int index = 0;
            for (auto arg : args)
            {
                if (arg.size() > INT_MAX || sqlite3_bind_text(raw, ++index, arg.data(),
                    static_cast<int>(arg.size()), SQLITE_TRANSIENT) != SQLITE_OK) throw std::runtime_error("STATE_BIND");
            }
        }

        bool Next()
        {
            int status = sqlite3_step(stmt.get());
            if (status == SQLITE_ROW) return true;
            if (status != SQLITE_DONE) throw std::runtime_error("STATE_READ");
            return false;
        }

        std::string Value(int column = 0)
        {
            const auto* data = reinterpret_cast<const char*>(sqlite3_column_blob(stmt.get(), column));
            const int size = sqlite3_column_bytes(stmt.get(), column);
            if (!data && size) throw std::bad_alloc();
            return data ? std::string(data, static_cast<size_t>(size)) : std::string();
        }
    };

}

#include "BBBMcpResultStore.h"

namespace
{
    class State
    {
        friend class Operators;
        friend class Scheduler;
        friend class Runtime;
        std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)> db{nullptr, sqlite3_close_v2};
        std::mutex lock;
        std::wstring file;
    public:
        explicit State(const wchar_t* path, const std::string& project) : file(path)
        {
            sqlite3* raw = nullptr;
            int status = sqlite3_open16(path, &raw);
            db.reset(raw);
            if (status != SQLITE_OK || sqlite3_busy_timeout(raw, 2000) != SQLITE_OK ||
                sqlite3_exec(raw, "PRAGMA foreign_keys=ON;PRAGMA cache_size=-256;PRAGMA temp_store=FILE;",
                    nullptr, nullptr, nullptr) != SQLITE_OK) throw std::runtime_error("STATE_OPEN");
            Statement check(raw, "SELECT value FROM service_meta WHERE key='project'", {});
            if (!check.Next() || check.Value() != project) throw std::runtime_error("STATE_PROJECT");
            Statement version(raw, "PRAGMA user_version", {});
            if (!version.Next() || version.Value() != "1") throw std::runtime_error("STATE_VERSION");
        }

        bool Connect(const std::string& owner)
        {
            std::lock_guard<std::mutex> guard(lock);
            Statement insert(db.get(), "INSERT OR IGNORE INTO clients(digest,touched) VALUES(?1,strftime('%s','now'))", {owner});
            insert.Next();
            bool recovered = sqlite3_changes(db.get()) == 0;
            if (recovered) Statement(db.get(), "UPDATE clients SET touched=strftime('%s','now') WHERE digest=?1", {owner}).Next();
            return recovered;
        }

        std::string Result(const std::string& owner, const std::string& batch, uint64_t step)
        {
            std::lock_guard<std::mutex> guard(lock);
            auto sql = OutputQuery("o.summary");
            Statement result(db.get(), sql.c_str(), {owner, batch, std::to_string(step)});
            if (!result.Next()) return {};
            return result.Value();
        }

        std::unique_ptr<ResultStream> Stream(const std::string& owner, const std::string& batch, uint64_t step)
        {
            auto stream = std::make_unique<ResultStream>();
            if (!stream->Open(file, owner, batch, step)) return nullptr;
            return stream;
        }
    };
}
