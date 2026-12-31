import re
from MCP.mcp_pipeline import COLLECTIONS


def collection(workflow, arguments, client, clients, catalog):
    """/** @param workflow 只读工作流 @param arguments 工具输入 @param client 归属 @param clients 客户端池 @param catalog 目录 @return 已校验分批任务 */"""
    tool, field, maximum = COLLECTIONS[workflow]
    if tool not in catalog.tools:
        raise ValueError("WORKFLOW_TOOL_UNAVAILABLE")
    operation = resolve([{"tool": tool, "arguments": arguments}], {}, {"owner": client}, clients)[0]
    args = operation["arguments"]
    item = catalog.prepare([operation])[0]
    if item["access"] != "read":
        raise ValueError("WORKFLOW_REQUIRES_READ")
    targets = args.pop(field)
    if not 1 <= len(targets) <= 10000:
        raise ValueError("WORKFLOW_TARGET_COUNT")
    initial = min(maximum, max(1, 1024 // max(1, args.get("sample_count", 1))))
    return {"tool": tool, "field": field, "maximum": maximum, "args": args, "targets": targets,
            "size": initial, "offset": 0, "workflow": workflow}


def next_chunk(plan, elapsed=0, size=0, contended=False):
    """/** @param plan 只读任务 @param elapsed 上次耗时 @param size 输出字节 @param contended 其他任务等待 @return 下一批实参 */"""
    count = plan["size"]
    if elapsed or size:
        if elapsed > 0.5 or size > 1048576 or contended:
            count = max(1, count // 2)
        elif elapsed < 0.15 and size < 524288:
            count = min(plan["maximum"], count * 2)
    offset = plan["offset"]
    subset = plan["targets"][offset:offset + count]
    plan.update(size=count, offset=offset + len(subset))
    return [{"tool": plan["tool"], "arguments": {**plan["args"], plan["field"]: subset}}]


def visit(value, lookup):
    """/** @param value 输入参数 @param lookup 只读引用解析 @return 实参，引用输出按数据处理 */"""
    if isinstance(value, list):
        return [visit(item, lookup) for item in value]
    if isinstance(value, dict):
        if set(value) == {"$ref"} and isinstance(value["$ref"], str) and not value["$ref"].startswith("#"):
            return lookup(value)
        if "$result" in value and set(value) <= {"$result", "step", "path"}:
            return lookup(value)
        return {key: visit(item, lookup) for key, item in value.items()}
    return value


def phases(operations, catalog):
    """/** @param operations 有序批次 @param catalog 目录 @return 仅向前引用的阶段与结果索引 */"""
    names, groups = {}, []
    if not isinstance(operations, list) or not 1 <= len(operations) <= 16:
        raise ValueError("BATCH_SIZE")
    start = 0
    for index, item in enumerate(operations):
        if not isinstance(item, dict) or set(item) - {"tool", "arguments", "id"} or "arguments" not in item:
            raise ValueError("OPERATION_SCHEMA")
        if item.get("tool") not in catalog.tools:
            raise ValueError(f"/operations/{index}/tool: unknown tool")
        refs = []
        visit(item["arguments"], refs.append)
        for ref in refs:
            if "$ref" in ref:
                source = names.get(ref["$ref"].split(".")[0])
                if source is None:
                    raise ValueError(f"/operations/{index}/arguments: expected earlier step")
                if source >= start:
                    groups.append(operations[start:index])
                    start = index
            else:
                path = ref.get("path", [])
                step = ref.get("step", 0)
                if (not isinstance(ref["$result"], str) or type(step) is not int or step < 0
                        or not isinstance(path, list) or len(path) > 32
                        or any(type(key) not in (int, str) for key in path)):
                    raise ValueError(f"/operations/{index}/arguments: invalid result reference")
        if "id" in item:
            name = item["id"]
            if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,64}", name) or name in names:
                raise ValueError(f"/operations/{index}/id: expected unique step name")
            names[name] = index
    return groups + [operations[start:]], names


def resolve(group, names, job, clients):
    """/** @param group 当前阶段 @param names 步骤索引 @param job 当前批次 @param clients 结果归属 @return 已取值的工具参数 */"""
    cache = {}

    def lookup(ref):
        if "$result" in ref:
            return clients.read_result(job["owner"], ref["$result"], step=ref.get("step", 0),
                                       path=ref.get("path"), view="full")["value"]
        name, *path = ref["$ref"].split(".")
        index = names[name]
        if index not in cache:
            if clients.outputs is None:
                cache[index] = job["results"][index]
            else:
                cache[index] = clients.read_result(job["owner"], job["id"], step=index, view="full")["value"]
        value = cache[index]
        for key in path:
            if isinstance(value, dict) and key in value:
                value = value[key]
            elif isinstance(value, list) and key.isdecimal() and len(key) <= 9 and int(key) < len(value):
                value = value[int(key)]
            else:
                raise ValueError("RESULT_PATH")
        return value

    return [{"tool": item["tool"], "arguments": visit(item["arguments"], lookup)} for item in group]
