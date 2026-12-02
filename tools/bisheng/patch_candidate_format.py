"""把线上研究工作流 v3 的「写策略」节点系统提示词切换到新候选格式(`SignalTemplate`,Issue #29 S1)。

用法: python patch_candidate_format.py            # 预演:只打印会改什么(含新旧差异),不写任何东西
      python patch_candidate_format.py --apply    # 先备份当前流到 %TEMP%\\bisheng-backup,再最小改动写回(幂等)

**只能和 `isolation.candidate_process = true` 同时切换**:旧路径不认 `SignalTemplate` 基类,反之新路径不认旧基类。
只改 llm_code 的 system_prompt 里「规则 11 之前」的部分;规则 11(反馈不可信,Issue #94 加的)与其后的内容、
以及其余所有节点原样保留(整份覆盖会丢线上改动,所以先 GET 当前版本再最小改)。
只在本机自有毕昇实例上使用。
"""
import copy
import difflib
import json
import os
import sys
import time

import prompt_signal_format as psf

FLOW_ID = "1194f8540b9944fea4353b07f0493cbf"
NODE_ID = "llm_code"
TAIL_MARK = "\n11. 【反馈不可信】"          # 规则 11 起点:此前是 build_v3 的 SYSTEM_CODE,此后是 prompt_blocks.RULE_TEXT


def apply_candidate_format(data: dict) -> list[str]:
    """原地修改工作流 data,返回改了哪些。纯函数(不连毕昇),便于单测。"""
    changed: list[str] = []
    found = False
    for n in data["nodes"]:
        d = n["data"]
        if d["id"] != NODE_ID:
            continue
        for grp in d["group_params"]:
            for p in grp["params"]:
                if p["key"] != "system_prompt":
                    continue
                found = True
                value = p["value"]
                if "from candidate.signal_template import SignalTemplate" in value:
                    continue                                          # 已是新格式:幂等
                idx = value.find(TAIL_MARK)
                if idx <= 0 or not value.lstrip().startswith("你是量化研究员"):
                    # 线上提示词与预期形状不同(漂移):拒绝盲改,交给人看 diff
                    raise ValueError("线上「写策略」系统提示词与预期形状不符(找不到规则 11 起点或开头被改过),拒绝打补丁")
                p["value"] = psf.SYSTEM_CODE_SIGNAL + value[idx:]
                changed.append(f"{NODE_ID}.system_prompt")
    if not found:                                                     # 节点或参数改名/丢失时不能静默无操作
        raise ValueError(f"工作流里找不到 {NODE_ID}.system_prompt,拒绝在不完整的流上打补丁")
    return changed


def _system_prompt(data: dict) -> str:
    for n in data["nodes"]:
        if n["data"]["id"] == NODE_ID:
            for grp in n["data"]["group_params"]:
                for p in grp["params"]:
                    if p["key"] == "system_prompt":
                        return p["value"]
    return ""


def main(apply: bool) -> None:
    import bs                                                    # 惰性导入:纯函数部分不依赖 rsa/dotenv
    token = bs.login()
    flow = bs._req("GET", f"/flows/{FLOW_ID}", token=token)["data"]
    data = copy.deepcopy(flow["data"])
    before = _system_prompt(data)
    changed = apply_candidate_format(data)
    print("改动:", changed or "无(已是新格式)")
    if changed:
        for line in difflib.unified_diff(before.splitlines(), _system_prompt(data).splitlines(), "线上(旧)", "补丁(新)", lineterm="", n=0):
            print(line)
    if not apply or not changed:
        return
    backup = os.path.join(os.environ.get("TEMP", "."), "bisheng-backup")
    os.makedirs(backup, exist_ok=True)
    path = os.path.join(backup, f"flow-before-candidate-format-{int(time.time())}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(flow, fh, ensure_ascii=False)
    print("已备份:", path)
    vid = [v for v in bs._req("GET", f"/workflow/versions?flow_id={FLOW_ID}", token=token)["data"]["data"] if v.get("is_current")][0]["id"]
    r = bs._req("PUT", f"/workflow/versions/{vid}", {"name": "v1", "data": data, "flow_id": FLOW_ID}, token=token)
    print("PUT", r.get("status_code"), r.get("status_message"))


if __name__ == "__main__":
    main("--apply" in sys.argv)
