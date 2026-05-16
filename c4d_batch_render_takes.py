"""
批量将文件夹下所有 .c4d 文件的"2级场次"添加到 Render Queue
========================================================

用法:
1. Cinema 4D 菜单: Extensions → Script Manager (扩展 → 脚本管理器)
2. 新建 Python 脚本, 把本文件内容粘贴进去
3. 点 Execute (执行) → 会弹出文件夹选择框, 选你的 .c4d 文件夹即可
4. 完成后打开: 菜单 Render → Render Queue (渲染 → 渲染队列), 点 Start Rendering
5. 渲染完成后, 把脚本顶部的 CLEANUP_MODE 设为 True 再执行一次, 即可清理所有副本

(可选) 如果嫌每次都要选文件夹麻烦, 可以把 SOURCE_FOLDER 写死成你的固定路径,
脚本会优先使用 SOURCE_FOLDER, 只有它为空或是占位符时才弹对话框.

逻辑说明:
- 递归扫描 SOURCE_FOLDER 下所有 .c4d 文件 (含子文件夹)
- 每个文件中, 找到主场次 → 1级场次 → 2级场次
- 为每个 2级场次 另存一份 .c4d 副本到 **同一目录** (文件名加 __take_xxx 后缀)
- 把所有副本添加到 Render Queue
- 假设每个文件有 3 个 2级场次, 则该文件会被加 3 次到队列

为什么副本和原文件放同目录?
C4D 工程的贴图/资源常用 "相对路径" 引用 (如 ./tex/wood.jpg),
副本如果存到子文件夹, 相对路径会失效 → 渲染时贴图丢失.
存到同目录可以让相对路径自然继承, 不需要重写资源路径.

代价: 源文件夹会临时多出 N×M 个 __take_*.c4d 文件,
渲染完用 CLEANUP_MODE = True 一键清理.
"""

import c4d
import os
import re
from c4d import documents


# ============ 配置 ============
SOURCE_FOLDER = ""                                  # 留空 → 执行时弹文件夹选择框; 写死路径 → 跳过对话框
TAKE_FILE_TAG = "__take_"                           # 副本文件名标记 (识别副本用,不要改成空字符串)
CLEANUP_MODE = False                                # True = 仅清理副本,不渲染
MAX_TAKES_PER_FILE = 0                              # 0 = 渲染所有 2级场次; >0 = 限制每个文件最多 N 个
# ==============================


def pick_folder_dialog():
    """弹出系统文件夹选择框,默认指向当前打开文档的所在目录"""
    default_path = ""
    active_doc = c4d.documents.GetActiveDocument()
    if active_doc:
        doc_path = active_doc.GetDocumentPath()
        if doc_path and os.path.isdir(doc_path):
            default_path = doc_path

    selected = c4d.storage.LoadDialog(
        title="选择包含 .c4d 文件的文件夹",
        flags=c4d.FILESELECT_DIRECTORY,
        def_path=default_path,
    )
    return selected   # 用户取消时返回 None


def is_take_copy(filename):
    """判断一个文件是不是脚本之前生成的副本"""
    return TAKE_FILE_TAG in os.path.basename(filename)


def find_c4d_files(folder):
    """递归查找所有原始 .c4d 文件 (跳过之前生成的副本)"""
    result = []
    for root, _, files in os.walk(folder):
        for f in files:
            if not f.lower().endswith(".c4d"):
                continue
            if f.startswith("."):
                continue
            if is_take_copy(f):
                continue   # 跳过副本本身, 防止重复处理
            result.append(os.path.join(root, f))
    return sorted(result)


def find_take_copies(folder):
    """递归查找所有副本文件 (用于清理)"""
    result = []
    for root, _, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(".c4d") and is_take_copy(f):
                result.append(os.path.join(root, f))
    return result


def get_second_level_takes(take_data):
    """返回所有"2级场次"列表 (主场次 → 1级 → 2级)"""
    second_level = []
    main_take = take_data.GetMainTake()

    first = main_take.GetDown()
    while first:
        sub = first.GetDown()
        while sub:
            second_level.append(sub)
            sub = sub.GetNext()
        first = first.GetNext()

    return second_level


def sanitize(name):
    """清理 take 名,使其可用作文件名"""
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", name).strip()
    return cleaned if cleaned else "take"


def cleanup(folder):
    """删除所有副本文件"""
    copies = find_take_copies(folder)
    print(f"[CLEANUP] 找到 {len(copies)} 个副本待删除")
    failed = 0
    for fp in copies:
        try:
            os.remove(fp)
            print(f"  [DEL] {fp}")
        except OSError as e:
            print(f"  [FAIL] {fp}  ({e})")
            failed += 1
    print(f"\n[CLEANUP] 完成, 删除 {len(copies) - failed} 个, 失败 {failed} 个")


def render_pass(folder):
    """主渲染流程: 扫描原文件 → 拆分 take 副本 → 加入 Render Queue"""
    files = find_c4d_files(folder)
    print(f"[INFO] 找到 {len(files)} 个 .c4d 原文件")
    if not files:
        return

    batch = documents.GetBatchRender()
    if batch is None:
        print("[ERROR] 无法获取 Batch Render")
        return

    total_added = 0
    skipped_no_takes = 0

    for fp in files:
        print(f"\n[FILE] {fp}")

        doc = documents.LoadDocument(
            fp,
            c4d.SCENEFILTER_OBJECTS
            | c4d.SCENEFILTER_MATERIALS
            | c4d.SCENEFILTER_DIALOGSALLOWED,
        )
        if doc is None:
            print("  [SKIP] 无法打开")
            continue

        take_data = doc.GetTakeData()
        if take_data is None:
            print("  [SKIP] 无场次系统")
            documents.KillDocument(doc)
            continue

        takes = get_second_level_takes(take_data)
        if MAX_TAKES_PER_FILE > 0:
            takes = takes[:MAX_TAKES_PER_FILE]

        if not takes:
            print("  [SKIP] 没有 2级场次")
            skipped_no_takes += 1
            documents.KillDocument(doc)
            continue

        print(f"  找到 {len(takes)} 个 2级场次")

        file_dir = os.path.dirname(fp)
        file_base = os.path.splitext(os.path.basename(fp))[0]

        for take in takes:
            take_name = take.GetName()
            safe = sanitize(take_name)
            new_name = f"{file_base}{TAKE_FILE_TAG}{safe}.c4d"
            new_path = os.path.join(file_dir, new_name)   # ← 同目录保存,贴图相对路径继承

            take_data.SetCurrentTake(take)

            ok = documents.SaveDocument(
                doc,
                new_path,
                c4d.SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST,
                c4d.FORMAT_C4DEXPORT,
            )
            if not ok:
                print(f"  [FAIL] 保存失败: {new_name}")
                continue

            batch.AddFile(new_path, batch.GetElementCount())
            total_added += 1
            print(f"  [ADD] {new_name}  (take: {take_name})")

        documents.KillDocument(doc)

    batch.WriteToFile()

    print("\n========================================")
    print(f"[DONE] 共添加 {total_added} 个渲染任务")
    print(f"[DONE] 跳过(无2级场次): {skipped_no_takes} 个文件")
    print("[NEXT] 打开 Render → Render Queue, 检查后点 Start Rendering")
    print("[NEXT] 渲染完成后, 把 CLEANUP_MODE 改为 True 再跑一次本脚本即可清理副本")
    print("========================================")


def resolve_folder():
    """决定本次使用的文件夹: 优先 SOURCE_FOLDER, 否则弹对话框"""
    # SOURCE_FOLDER 写死了且存在 → 直接用
    if SOURCE_FOLDER and os.path.isdir(SOURCE_FOLDER):
        print(f"[INFO] 使用脚本内配置的文件夹: {SOURCE_FOLDER}")
        return SOURCE_FOLDER

    # SOURCE_FOLDER 写死但不存在 → 提示, 然后转弹对话框
    if SOURCE_FOLDER:
        print(f"[WARN] SOURCE_FOLDER 路径不存在: {SOURCE_FOLDER}")
        print("[INFO] 改为弹出对话框选择文件夹...")

    folder = pick_folder_dialog()
    if not folder:
        print("[INFO] 已取消选择")
        return None
    if not os.path.isdir(folder):
        print(f"[ERROR] 选中的不是有效文件夹: {folder}")
        return None
    print(f"[INFO] 选中的文件夹: {folder}")
    return folder


def main():
    folder = resolve_folder()
    if folder is None:
        return

    if CLEANUP_MODE:
        cleanup(folder)
    else:
        render_pass(folder)


if __name__ == "__main__":
    main()
