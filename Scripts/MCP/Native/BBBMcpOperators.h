#pragma once

namespace
{
    class Transaction
    {
        sqlite3* db;
    public:
        explicit Transaction(sqlite3* handle) : db(handle)
        {
            Statement(db, "BEGIN IMMEDIATE", {}).Next();
        }
        void Commit()
        {
            Statement(db, "COMMIT", {}).Next();
            db = nullptr;
        }
        ~Transaction()
        {
            if (db) sqlite3_exec(db, "ROLLBACK", nullptr, nullptr, nullptr);
        }
    };

    int64_t Now()
    {
        return std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
    }

    class Operators
    {
        State& state;
        sqlite3* db;
        uint64_t revision = 0;

        std::string Scalar(const char* query, std::initializer_list<std::string_view> args)
        {
            Statement row(db, query, args);
            return row.Next() ? row.Value() : std::string();
        }

        void Collect()
        {
            const auto now = std::to_string(Now());
            Statement(db, "DELETE FROM operator_pauses WHERE json_extract(payload,'$.until')<=CAST(? AS INTEGER)", {now}).Next();
            Statement(db, "DELETE FROM operators WHERE (json_extract(payload,'$.ended')=1 OR "
                "json_extract(payload,'$.last_seen')<=CAST(? AS INTEGER)-300) AND NOT EXISTS(SELECT 1 FROM jobs WHERE "
                "owner=operators.owner AND json_extract(payload,'$.environment')='editor' AND (json_extract(payload,'$.status') IN ('queued','running') OR json_extract(payload,'$.pie')=1 "
                "OR json_array_length(payload,'$.activities')>0 OR json_array_length(payload,'$.owned_dirty')>0 "
                "OR json_array_length(payload,'$.coordination.packages')>0))", {now}).Next();
            if (sqlite3_changes(db)) ++revision;
        }

        std::string View(const std::string& owner)
        {
            return Scalar("SELECT json_object('id',json_extract(o.payload,'$.id'),'task',json_extract(o.payload,'$.task'),"
                "'level',json_extract(o.payload,'$.level'),'last_seen',json_extract(o.payload,'$.last_seen'),"
                "'state',CASE WHEN json_extract(o.payload,'$.ended')=1 THEN 'releasing' WHEN p.target IS NOT NULL THEN 'paused' "
                "WHEN EXISTS(SELECT 1 FROM jobs j WHERE j.owner=o.owner AND json_extract(j.payload,'$.environment')='editor' "
                "AND json_extract(j.payload,'$.status')='running') THEN 'running' "
                "WHEN EXISTS(SELECT 1 FROM jobs j WHERE j.owner=o.owner AND json_extract(j.payload,'$.environment')='editor' "
                "AND json_extract(j.payload,'$.status')='queued') THEN 'waiting' "
                "ELSE 'idle' END, 'pause',json(p.payload)) FROM operators o LEFT JOIN operator_pauses p "
                "ON p.target=json_extract(o.payload,'$.id') WHERE o.owner=?1", {owner});
        }

        std::string Apply(const std::string& owner, const std::string& action, yyjson_val* args)
        {
            const auto now = std::to_string(Now());
            auto target = Text(yyjson_obj_get(args, "operator"));
            if (yyjson_obj_get(args, "operator") && target.empty()) throw Rejection{"OPERATOR_UNKNOWN"};
            auto account = target.empty() ? owner : Scalar("SELECT owner FROM operators WHERE json_extract(payload,'$.id')=?1", {target});
            if (account.empty()) throw Rejection{"OPERATOR_UNKNOWN"};
            bool pause = action == "pause_operator" || action == "resume_operator";
            if (account != owner || pause)
            {
                if (Scalar("SELECT json_extract(payload,'$.level') FROM operators WHERE owner=?1 AND json_extract(payload,'$.ended')=0",
                    {owner}) != "0") throw Rejection{"OPERATOR_LEVEL_REQUIRED"};
            }
            auto identity = Scalar("SELECT json_extract(payload,'$.id') FROM operators WHERE owner=?1", {account});
            if (action == "finish")
            {
                if (!identity.empty())
                {
                    Statement(db, "UPDATE operators SET payload=json_set(payload,'$.level',2,'$.ended',json('true'),"
                        "'$.release_at',CAST(?2 AS INTEGER)) WHERE owner=?1", {account, now}).Next();
                    Statement(db, "DELETE FROM operator_pauses WHERE target=?1", {identity}).Next();
                    Collect();
                }
                return "{\"status\":\"released\",\"next\":null}";
            }
            if (pause)
            {
                if (target.empty()) throw Rejection{"OPERATOR_UNKNOWN"};
                if (action == "resume_operator")
                {
                    Statement(db, "DELETE FROM operator_pauses WHERE target=?1", {target}).Next();
                    return "{\"operator\":" + Quote(target) + ",\"status\":\"resumed\"}";
                }
                auto* lease = yyjson_obj_get(args, "lease_seconds");
                if (lease && (!yyjson_is_num(lease) || yyjson_get_num(lease) < 1 || yyjson_get_num(lease) > 300))
                    throw Rejection{"PAUSE_LEASE_RANGE"};
                auto until = std::to_string(Now() + (lease ? static_cast<int64_t>(yyjson_get_num(lease)) : 60));
                auto actor = Scalar("SELECT json_extract(payload,'$.id') FROM operators WHERE owner=?1", {owner});
                auto record = "{\"until\":" + until + ",\"by\":" + Quote(actor) + "}";
                Statement(db, "INSERT OR REPLACE INTO operator_pauses VALUES(?1,?2)", {target, record}).Next();
                return "{\"operator\":" + Quote(target) + ",\"until\":" + until + ",\"by\":" + Quote(actor) + "}";
            }
            if (action != "join" && action != "update") throw Rejection{"CONTROL_ACTION"};
            auto* taskField = yyjson_obj_get(args, "task");
            auto* levelField = yyjson_obj_get(args, "level");
            auto task = taskField ? Text(taskField) : Scalar("SELECT json_extract(payload,'$.task') FROM operators WHERE owner=?1", {account});
            if (task.empty() || task.find_first_not_of(" \t") == std::string::npos || task.find_first_of("\r\n") != std::string::npos ||
                task.find('\0') != std::string::npos || std::count_if(task.begin(), task.end(),
                    [](unsigned char ch) { return (ch & 192) != 128; }) > 20) throw Rejection{"OPERATOR_TASK_INVALID"};
            if (levelField && (!yyjson_is_uint(levelField) || yyjson_get_uint(levelField) > 2)) throw Rejection{"OPERATOR_LEVEL"};
            if (identity.empty())
            {
                if (Scalar("SELECT count(*)>=256 FROM operators", {}) == "1") throw Rejection{"OPERATOR_CAPACITY"};
                identity = Token().substr(0, 12);
                Statement(db, "INSERT INTO operators VALUES(?1,json_object('id',?2,'level',2,'joined',CAST(?3 AS INTEGER),'ended',json('false')))",
                    {account, identity, now}).Next();
            }
            if (Scalar("SELECT json_extract(payload,'$.ended') FROM operators WHERE owner=?1", {account}) != "0")
                throw Rejection{"OPERATOR_DRAINING"};
            auto level = levelField ? Encode(levelField) : Scalar("SELECT json_extract(payload,'$.level') FROM operators WHERE owner=?1", {account});
            Statement(db, "UPDATE operators SET payload=json_set(payload,'$.level',CAST(?2 AS INTEGER),'$.task',?3,"
                "'$.last_seen',CAST(?4 AS INTEGER)) WHERE owner=?1", {account, level, task, now}).Next();
            return View(account);
        }

    public:
        explicit Operators(State& storage) : state(storage), db(storage.db.get()) {}

        std::string Task(const std::string& owner)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement(db, "UPDATE operators SET payload=json_set(payload,'$.last_seen',CAST(?2 AS INTEGER)) "
                "WHERE owner=?1 AND json_extract(payload,'$.ended')=0 AND json_extract(payload,'$.last_seen') "
                "BETWEEN CAST(?2 AS INTEGER)-299 AND CAST(?2 AS INTEGER)-15", {owner, std::to_string(Now())}).Next();
            if (!sqlite3_changes(db) && Scalar("SELECT json_extract(payload,'$.last_seen')<=CAST(?2 AS INTEGER)-300 "
                "FROM operators WHERE owner=?1", {owner, std::to_string(Now())}) == "1") Collect();
            return Scalar("SELECT json_extract(payload,'$.task') FROM operators WHERE owner=?1 AND json_extract(payload,'$.ended')=0", {owner});
        }

        std::string Manage(const std::string& owner, const std::string& action, yyjson_val* args, const std::string& request = {})
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Transaction transaction(db);
            Collect();
            auto fingerprint = request.empty() ? "" : Digest(action + Encode(args));
            if (!request.empty())
            {
                Statement previous(db, "SELECT fingerprint,json_extract(outcome,'$.result') FROM requests WHERE owner=?1 AND identity=?2",
                    {owner, request});
                if (previous.Next())
                {
                    if (previous.Value() != fingerprint) throw Rejection{"REQUEST_ID_REUSED"};
                    if (previous.Value(1).empty()) throw Rejection{"EXECUTION_UNVERIFIED"};
                    return previous.Value(1);
                }
            }
            auto result = Apply(owner, action, args);
            if (!request.empty())
                Statement(db, "INSERT INTO requests VALUES(?1,?2,?3,json_object('result',json(?4)),strftime('%s','now'))",
                    {owner, request, fingerprint, result}).Next();
            Statement(db, "INSERT INTO operator_audit(payload) SELECT json_object('at',CAST(strftime('%s','now') AS INTEGER),"
                "'action',?1,'actor',json_extract(payload,'$.id'),'target',?3) FROM operators WHERE owner=?2",
                {action, owner, Text(yyjson_obj_get(args, "operator"))}).Next();
            Statement(db, "DELETE FROM operator_audit WHERE sequence<(SELECT MAX(sequence)-2048 FROM operator_audit)", {}).Next();
            transaction.Commit();
            ++revision;
            return result;
        }

        std::string Current(const std::string& owner)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Collect();
            if (Scalar("SELECT json_extract(payload,'$.ended') FROM operators WHERE owner=?1", {owner}) != "0") return "null";
            auto item = View(owner);
            return item.empty() ? "null" : item;
        }

        std::string Recovery(const std::string& owner)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            auto batch = Scalar("SELECT identity FROM jobs WHERE owner=?1 AND json_extract(payload,'$.environment')='editor' "
                "AND json_extract(payload,'$.coordination.phase')='fault' ORDER BY rowid LIMIT 1", {owner});
            auto next = batch.empty() ? std::string("{\"tool\":\"inspect\",\"arguments\":{\"wait_seconds\":30}}") :
                "{\"tool\":\"control\",\"arguments\":{\"action\":\"recover\",\"batch\":" + Quote(batch) + "}}";
            return "{\"status\":\"rejected\",\"code\":\"OPERATOR_DRAINING\",\"next\":" + next + "}";
        }

        std::string Pool()
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Collect();
            Statement rows(db, "SELECT owner FROM operators ORDER BY json_extract(payload,'$.level'),json_extract(payload,'$.id') LIMIT 256", {});
            std::string values;
            int count = 0;
            while (rows.Next())
            {
                if (count++) values += ',';
                values += View(rows.Value());
            }
            return "{\"revision\":" + std::to_string(revision) + ",\"count\":" + std::to_string(count) + ",\"items\":[" + values + "]}";
        }
    };
}
