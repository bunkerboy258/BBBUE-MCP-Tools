#pragma once

namespace
{
    /** 仅回收由当前网关启动且宿主和世界代际均匹配的 PIE */
    class Runtime
    {
        State& state;
        Host& host;
        Events& events;
        sqlite3* db;
        int64_t nextCheck = 0;

        struct Lease
        {
            std::string batch, owner, instance;
            uint64_t generation = 0;
            int64_t started = 0, touched = 0;
            bool ended = false;
        };

        Lease Current()
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement row(db, "SELECT j.identity,j.owner,json_extract(j.payload,'$.host_instance'),"
                "json_extract(j.payload,'$.lease.generation'),json_extract(j.payload,'$.lease.started'),"
                "json_extract(j.payload,'$.lease.touched'),coalesce(json_extract(o.payload,'$.ended'),1) "
                "FROM jobs j LEFT JOIN operators o ON o.owner=j.owner WHERE json_extract(j.payload,'$.environment')='editor' "
                "AND json_extract(j.payload,'$.pie')=1 AND json_extract(j.payload,'$.lease') IS NOT NULL LIMIT 1", {});
            if (!row.Next()) return {};
            return {row.Value(), row.Value(1), row.Value(2), std::stoull(row.Value(3)), std::stoll(row.Value(4)),
                std::stoll(row.Value(5)), row.Value(6) == "1"};
        }

        void Release(const std::string& batch)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement(db, "UPDATE jobs SET payload=json_remove(json_set(payload,'$.pie',json('false'),"
                "'$.revision',json_extract(payload,'$.revision')+1),'$.lease') WHERE identity=?1", {batch}).Next();
        }

        void Save(const Lease& lease)
        {
            auto record = "{\"started\":" + std::to_string(lease.started) + ",\"touched\":" + std::to_string(lease.touched) +
                ",\"generation\":" + std::to_string(lease.generation) + "}";
            std::lock_guard<std::mutex> guard(state.lock);
            Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.pie',json('true'),'$.host_instance',?2,'$.lease',json(?3)) "
                "WHERE identity=?1", {lease.batch,lease.instance,record}).Next();
            if (sqlite3_changes(db) != 1) throw Rejection{"PIE_LEASE_LOST"};
        }

        Host::Observation Wait(const std::string& instance, bool running)
        {
            auto deadline = GetTickCount64() + 30000;
            do
            {
                auto now = host.Observe(instance);
                if (now.pie == running && (!running || now.generation)) return now;
                Sleep(100);
            }
            while (GetTickCount64() < deadline);
            throw Rejection{"PIE_TRANSITION_UNVERIFIED"};
        }

        bool Lead(const std::string& owner)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement check(db, "SELECT 1 FROM operators WHERE owner=?1 AND json_extract(payload,'$.ended')=0 "
                "AND json_extract(payload,'$.level')=0", {owner});
            return check.Next();
        }

    public:
        Runtime(State& storage, Host& editor, Events& journal) :
            state(storage), host(editor), events(journal), db(storage.db.get()) {}

        void Require(const std::string& batch)
        {
            auto lease = Current();
            if (lease.batch != batch) throw Rejection{"PIE_LEASE_LOST"};
            auto snapshot = host.Observe(lease.instance);
            if (!snapshot.pie || snapshot.generation != lease.generation) throw Rejection{"PIE_GENERATION_CHANGED"};
        }

        void End(const std::string& batch, bool restore)
        {
            auto lease = Current();
            if (lease.batch != batch) return;
            Require(batch);
            if (restore)
                host.Apply(lease.instance,"BBBMcpRuntimeToolset","profile_scene_gpu","{\"action\":\"restore\"}");
            host.Apply(lease.instance, "EditorAppToolset", "StopPIE", "{}");
            Wait(lease.instance, false);
            Release(lease.batch);
        }

        void Tick()
        {
            auto time = Now();
            if (time < nextCheck) return;
            nextCheck = time + 1;
            auto lease = Current();
            if (lease.batch.empty()) return;
            bool expired = time - lease.started >= 180;
            if (!expired && !lease.ended && time - lease.touched < 30) return;
            auto snapshot = host.Observe();
            if (!snapshot.pie || snapshot.instance != lease.instance || snapshot.generation != lease.generation)
            {
                Release(lease.batch);
                return;
            }
            if (!expired && !snapshot.activities.empty()) return;
            nextCheck = time + 15;
            host.Apply(lease.instance, "EditorAppToolset", "StopPIE", "{}");
            Wait(lease.instance, false);
            Release(lease.batch);
            events.Append("app.StopPIE", "complete", {}, expired ? "PIE_LEASE_EXPIRED" :
                lease.ended ? "PIE_OWNER_ENDED" : "PIE_IDLE_TIMEOUT", lease.batch);
        }

        std::string Invoke(const std::string& owner, const std::string& batch, yyjson_val* spec,
            const Prepared& plan, bool& dispatched, Packages& activities, Packages& waiting, std::string& instance)
        {
            auto definition = Text(yyjson_obj_get(spec, "definition"));
            auto name = Text(yyjson_obj_get(spec, "name"));
            auto action = Text(yyjson_obj_get(spec, "action"));
            bool start = name == "StartPIE" || action == "start_pie";
            bool stop = name == "StopPIE" || action == "stop_pie";
            auto snapshot = host.Observe();
            auto lease = Current();
            if (!lease.batch.empty() && (!snapshot.pie || snapshot.instance != lease.instance || snapshot.generation != lease.generation))
            {
                Release(lease.batch);
                lease = {};
            }
            if (snapshot.pie && lease.owner != owner && !(stop && Lead(owner))) throw Rejection{"PIE_OWNED"};
            if (start && snapshot.pie) throw Rejection{"PIE_ALREADY_ACTIVE"};
            if (plan.world == "editor" && snapshot.pie) throw Rejection{"EDITOR_WORLD_REQUIRED"};
            if ((plan.world == "pie" || stop) && !snapshot.pie) throw Rejection{"PIE_REQUIRED"};
            if (start && snapshot.blocking) throw Rejection{"ACTIVITY_RUNNING"};
            dispatched = plan.access != "read";
            auto result = host.Apply(snapshot.instance, definition, name, plan.wire);
            auto after = start || stop ? Wait(snapshot.instance, start) : host.Observe(snapshot.instance);
            if (stop)
            {
                if (!lease.batch.empty()) Release(lease.batch);
                return result;
            }
            if (!snapshot.pie && after.pie)
            {
                lease = {batch, owner, snapshot.instance, after.generation, Now(), Now(), false};
                Save(lease);
            }
            if (snapshot.pie && lease.owner == owner)
            {
                if (!after.pie) Release(lease.batch);
                else
                {
                    if (after.generation != lease.generation) throw Rejection{"PIE_GENERATION_CHANGED"};
                    lease.touched = Now();
                    Save(lease);
                }
            }
            instance = snapshot.instance;
            for (auto& id : after.activities)
            {
                if (snapshot.activities.count(id)) continue;
                activities.insert(id);
                if (after.waiting.count(id)) waiting.insert(id);
            }
            return result;
        }
    };
}
