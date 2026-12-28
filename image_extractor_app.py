import os
import zipfile
import fitz  # PyMuPDF
import threading
import io
import queue
import tkinter as tk
from tkinter import filedialog, messagebox, Canvas, Scrollbar, Text
import ttkbootstrap as tb
from ttkbootstrap.constants import *
from PIL import Image, ImageTk

APP_NAME = "文件圖片網格預覽與批次萃取工具 (Pro)"

# ==================================
# 莫蘭迪色系色票定義 (Morandi Palette)
# ==================================
COLOR_BG = "#F4F3EF"         # 整體視窗背景：溫潤燕麥灰
COLOR_CARD = "#EAE8E2"       # 卡片/區塊背景：柔和象牙灰
COLOR_DROP_BG = "#E3E1DA"    # 區塊背景：微深燕麥灰
COLOR_PRIMARY = "#7D8C82"    # 主要按鈕/點綴：莫蘭迪霧綠
COLOR_SUCCESS = "#6E8387"    # 成功/執行：莫蘭迪灰藍
COLOR_WARN = "#C49A6C"       # 暫停/警告：莫蘭迪暖駝
COLOR_DANGER = "#C27878"     # 停止/重置：莫蘭迪乾燥玫瑰
COLOR_TEXT = "#4A4A4A"       # 文字顏色：柔和深灰
COLOR_CANVAS = "#2C2F2E"     # 圖片預覽畫布：沉穩墨灰

# ==================================
# 全域狀態與執行緒控制
# ==================================
input_file_paths = []
output_folder_path = ""
gallery_items = []

# 控制旗標
pause_event = threading.Event()
pause_event.set()  # set = 執行中, clear = 暫停中
stop_flag = False
is_working = False
active_task = ""   # "scan" 或 "save"

ui_queue = queue.Queue()

def safe_ui(func, *args, **kwargs):
    """確保所有 UI 更新都在主執行緒執行，避免打包 EXE 後崩潰"""
    ui_queue.put((func, args, kwargs))

def process_ui_queue():
    try:
        while True:
            func, args, kwargs = ui_queue.get_nowait()
            func(*args, **kwargs)
    except queue.Empty:
        pass
    window.after(30, process_ui_queue)

# ==================================
# 控制邏輯（暫停 / 繼續 / 停止）
# ==================================
def update_control_buttons(working: bool):
    global is_working
    is_working = working
    if working:
        scan_btn.config(state="disabled")
        save_btn.config(state="disabled")
        file_btn.config(state="disabled")
        reset_btn.config(state="disabled")
        pause_btn.config(state="normal", text="⏸ 暫停")
        stop_btn.config(state="normal")
    else:
        scan_btn.config(state="normal")
        save_btn.config(state="normal")
        file_btn.config(state="normal")
        reset_btn.config(state="normal")
        pause_btn.config(state="disabled", text="⏸ 暫停")
        stop_btn.config(state="disabled")
        pause_event.set()

def toggle_pause():
    if not is_working:
        return
    if pause_event.is_set():
        pause_event.clear()
        pause_btn.config(text="▶ 繼續")
        status_label.config(text="已暫停作業...")
    else:
        pause_event.set()
        pause_btn.config(text="⏸ 暫停")
        status_label.config(text="繼續作業中...")

def request_stop():
    global stop_flag
    if not is_working:
        return
    stop_flag = True
    pause_event.set()  # 若處於暫停狀態，先喚醒執行緒讓它結束
    status_label.config(text="正在停止作業...")

def wait_if_paused():
    """在迴圈中檢查暫停與停止旗標"""
    while not pause_event.is_set():
        if stop_flag:
            return False
        threading.Event().wait(0.1)
    return not stop_flag

# ==================================
# 檔案與路徑設定處理
# ==================================
def set_input_files(file_paths):
    global input_file_paths
    if not file_paths:
        return
    cleaned = [p.strip('"{ }') for p in file_paths if p]
    input_file_paths = cleaned

    source_label.config(text=f"已載入 {len(input_file_paths)} 個來源檔案")

    path_display_box.config(state="normal")
    path_display_box.delete("1.0", tk.END)
    for idx, p in enumerate(input_file_paths, 1):
        path_display_box.insert(tk.END, f"[{idx}] {p}\n")
    path_display_box.config(state="disabled")

    clear_gallery()

def choose_files():
    file_paths = filedialog.askopenfilenames(
        title="選擇要萃取圖片的檔案（可多選）",
        filetypes=[
            ("支援的檔案", "*.pdf;*.docx;*.pptx"),
            ("PDF 檔案", "*.pdf"),
            ("Word 檔案", "*.docx"),
            ("PowerPoint 檔案", "*.pptx"),
            ("所有檔案", "*.*")
        ]
    )
    if file_paths:
        set_input_files(file_paths)

def choose_output_folder():
    global output_folder_path
    folder_path = filedialog.askdirectory(title="選擇輸出儲存資料夾")
    if not folder_path:
        return
    output_folder_path = folder_path
    output_mode_var.set("custom")
    output_path_box.config(state="normal")
    output_path_box.delete("1.0", tk.END)
    output_path_box.insert(tk.END, folder_path)
    output_path_box.config(state="disabled")

def on_output_mode_change():
    if output_mode_var.get() == "ok_folder":
        folder_btn.config(state="disabled")
        output_path_box.config(state="normal")
        output_path_box.delete("1.0", tk.END)
        output_path_box.insert(tk.END, "將於各個原始文件所在的資料夾內自動建立「OK」資料夾並輸出圖片")
        output_path_box.config(state="disabled")
    else:
        folder_btn.config(state="normal")
        output_path_box.config(state="normal")
        output_path_box.delete("1.0", tk.END)
        output_path_box.insert(tk.END, output_folder_path if output_folder_path else "尚未選擇自訂資料夾")
        output_path_box.config(state="disabled")

def clear_gallery():
    global gallery_items
    for widget in grid_container.winfo_children():
        widget.destroy()
    gallery_items.clear()
    count_label.config(text="共 0 張圖片 (已勾選: 0)")
    status_label.config(text="待命中")
    progress['value'] = 0

def reset_app():
    global input_file_paths, output_folder_path, stop_flag
    if is_working:
        return
    input_file_paths = []
    output_folder_path = ""
    stop_flag = False

    source_label.config(text="尚未選擇來源檔案")
    path_display_box.config(state="normal")
    path_display_box.delete("1.0", tk.END)
    path_display_box.config(state="disabled")

    batch_name_entry.delete(0, tk.END)
    output_mode_var.set("ok_folder")
    on_output_mode_change()
    clear_gallery()

# ==================================
# 掃描與萃取圖片（背景執行緒）
# ==================================
def start_scan_thread():
    global stop_flag
    if not input_file_paths:
        messagebox.showwarning("提醒", "請先選擇來源檔案！")
        return
    if is_working:
        return

    clear_gallery()
    stop_flag = False
    pause_event.set()
    update_control_buttons(True)
    threading.Thread(target=scan_worker, daemon=True).start()

def scan_worker():
    global stop_flag
    extracted_raw = []
    total_files = len(input_file_paths)

    safe_ui(status_label.config, text="正在分析檔案結構...")
    safe_ui(progress.configure, value=0)

    try:
        for f_idx, file_path in enumerate(input_file_paths):
            if not wait_if_paused():
                safe_ui(status_label.config, text="已停止萃取作業")
                safe_ui(update_control_buttons, False)
                return

            doc_base = os.path.splitext(os.path.basename(file_path))[0]
            ext = os.path.splitext(file_path)[1].lower()
            source_dir = os.path.dirname(file_path)

            safe_ui(status_label.config, text=f"讀取檔案 ({f_idx + 1}/{total_files})：{os.path.basename(file_path)}")

            if ext in ['.docx', '.pptx']:
                with zipfile.ZipFile(file_path, 'r') as zip_ref:
                    media_files = [
                        f for f in zip_ref.namelist()
                        if f.startswith(('word/media/', 'ppt/media/')) and os.path.basename(f)
                    ]
                    media_files.sort()
                    for m_idx, file_info in enumerate(media_files):
                        if not wait_if_paused():
                            safe_ui(status_label.config, text="已停止萃取作業")
                            safe_ui(update_control_buttons, False)
                            return

                        orig_name = os.path.basename(file_info)
                        img_bytes = zip_ref.read(file_info)
                        try:
                            img = Image.open(io.BytesIO(img_bytes))
                            img.load()
                            thumb = img.copy()
                            thumb.thumbnail((150, 150))
                            extracted_raw.append({
                                'orig_filename': f"{doc_base}_{orig_name}",
                                'orig_ext': os.path.splitext(orig_name)[1].lower() or ".png",
                                'source_dir': source_dir,
                                'bytes': img_bytes,
                                'thumb_img': thumb
                            })
                        except Exception:
                            continue

            elif ext == '.pdf':
                doc = fitz.open(file_path)
                try:
                    for p_idx in range(len(doc)):
                        page = doc[p_idx]
                        images = page.get_images(full=True)
                        for img_idx, img_info in enumerate(images):
                            if not wait_if_paused():
                                doc.close()
                                safe_ui(status_label.config, text="已停止萃取作業")
                                safe_ui(update_control_buttons, False)
                                return

                            xref = img_info[0]
                            base_image = doc.extract_image(xref)
                            img_bytes = base_image["image"]
                            image_ext = "." + base_image["ext"].lower()
                            orig_name = f"{doc_base}_p{p_idx + 1}_img{img_idx + 1}{image_ext}"
                            try:
                                img = Image.open(io.BytesIO(img_bytes))
                                img.load()
                                thumb = img.copy()
                                thumb.thumbnail((150, 150))
                                extracted_raw.append({
                                    'orig_filename': orig_name,
                                    'orig_ext': image_ext,
                                    'source_dir': source_dir,
                                    'bytes': img_bytes,
                                    'thumb_img': thumb
                                })
                            except Exception:
                                continue
                finally:
                    doc.close()

            pct = int(((f_idx + 1) / total_files) * 70)
            safe_ui(progress.configure, value=pct)

        if not extracted_raw:
            safe_ui(status_label.config, text="未找到任何圖片")
            safe_ui(messagebox.showinfo, "提示", "所選檔案中未找到任何可讀取的圖片。")
            safe_ui(update_control_buttons, False)
            return

        # 交給主執行緒建立預覽網格
        safe_ui(render_gallery, extracted_raw)

    except Exception as e:
        safe_ui(status_label.config, text="解析失敗")
        safe_ui(messagebox.showerror, "錯誤", f"讀取過程發生錯誤：\n{str(e)}")
        safe_ui(update_control_buttons, False)

def render_gallery(extracted_raw):
    global gallery_items
    COLUMNS = 4
    total_raw = len(extracted_raw)

    for idx, data in enumerate(extracted_raw):
        photo_thumb = ImageTk.PhotoImage(data['thumb_img'])
        row = idx // COLUMNS
        col = idx % COLUMNS

        card = tk.Frame(grid_container, bg=COLOR_CARD, bd=1, relief="solid", padx=4, pady=4)
        card.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")

        img_lbl = tk.Label(card, image=photo_thumb, bg=COLOR_CARD)
        img_lbl.image = photo_thumb
        img_lbl.pack(pady=(2, 4))

        check_var = tb.BooleanVar(value=True)
        chk = tk.Checkbutton(
            card,
            text=f"#{idx + 1} 選取",
            variable=check_var,
            bg=COLOR_CARD,
            fg=COLOR_TEXT,
            selectcolor=COLOR_BG,
            activebackground=COLOR_CARD,
            font=("Microsoft JhengHei UI", 9, "bold"),
            command=update_check_count
        )
        chk.pack(anchor="w")

        # 單一檔名修改輸入框（不含副檔名）
        stem = os.path.splitext(data['orig_filename'])[0]
        name_var = tk.StringVar(value=stem)
        name_entry = tk.Entry(
            card,
            textvariable=name_var,
            font=("Microsoft JhengHei UI", 9),
            width=22,
            bg="#FFFFFF",
            fg=COLOR_TEXT,
            relief="solid",
            bd=1
        )
        name_entry.pack(pady=(2, 2), fill=tk.X)

        ext_lbl = tk.Label(
            card,
            text=f"原格式: {data['orig_ext'].replace('.', '').upper()}",
            font=("Microsoft JhengHei UI", 8),
            bg=COLOR_CARD,
            fg="#7A7A7A"
        )
        ext_lbl.pack(anchor="e")

        gallery_items.append({
            'orig_filename': data['orig_filename'],
            'orig_ext': data['orig_ext'],
            'source_dir': data['source_dir'],
            'bytes': data['bytes'],
            'thumb': photo_thumb,
            'var': check_var,
            'name_var': name_var
        })

    progress['value'] = 100
    update_check_count()
    status_label.config(text=f"已從 {len(input_file_paths)} 個文件載入 {total_raw} 張圖片！")
    update_control_buttons(False)

# ==================================
# 選取與批次改名功能
# ==================================
def select_all():
    for item in gallery_items:
        item['var'].set(True)
    update_check_count()

def deselect_all():
    for item in gallery_items:
        item['var'].set(False)
    update_check_count()

def update_check_count():
    selected_count = sum(1 for item in gallery_items if item['var'].get())
    count_label.config(text=f"共 {len(gallery_items)} 張圖片 (已勾選: {selected_count})")

def apply_batch_rename():
    prefix = batch_name_entry.get().strip()
    if not prefix:
        messagebox.showwarning("提醒", "請先輸入整批改名的名稱（例如：總資料）！")
        return

    selected = [item for item in gallery_items if item['var'].get()]
    if not selected:
        messagebox.showwarning("提醒", "目前沒有勾選任何圖片可套用改名！")
        return

    # 依數量自動決定補零位數，至少兩碼 (01, 02...)
    pad_width = max(2, len(str(len(selected))))
    for idx, item in enumerate(selected, 1):
        new_stem = f"{prefix}{str(idx).zfill(pad_width)}"
        item['name_var'].set(new_stem)

    status_label.config(text=f"已將 {len(selected)} 張已勾選圖片重新命名為「{prefix}01」起...")

# ==================================
# 輸出圖片（背景執行緒）
# ==================================
def sanitize_filename(name: str) -> str:
    invalid = '<>:"/\\|?*'
    for ch in invalid:
        name = name.replace(ch, '_')
    return name.strip() or "image"

def start_save_thread():
    global output_folder_path, stop_flag
    if not gallery_items:
        messagebox.showwarning("提醒", "目前沒有可輸出的圖片！")
        return
    if is_working:
        return

    selected = [item for item in gallery_items if item['var'].get()]
    if not selected:
        messagebox.showwarning("提醒", "尚未勾選任何圖片！")
        return

    mode = output_mode_var.get()
    if mode == "custom" and not output_folder_path:
        folder_path = filedialog.askdirectory(title="選擇輸出儲存資料夾")
        if not folder_path:
            return
        output_folder_path = folder_path
        on_output_mode_change()

    fmt_choice = format_var.get()
    quality_val = quality_scale.get()
    scale_choice = scale_var.get()

    stop_flag = False
    pause_event.set()
    update_control_buttons(True)
    progress['value'] = 0

    threading.Thread(
        target=save_worker,
        args=(selected, mode, output_folder_path, fmt_choice, quality_val, scale_choice),
        daemon=True
    ).start()

def save_worker(selected, mode, custom_dir, fmt_choice, quality_val, scale_choice):
    total = len(selected)
    saved_count = 0

    try:
        for idx, item in enumerate(selected):
            if not wait_if_paused():
                safe_ui(status_label.config, text=f"已停止輸出（已儲存 {saved_count}/{total} 張）")
                safe_ui(update_control_buttons, False)
                return

            # 決定輸出資料夾
            if mode == "ok_folder":
                target_dir = os.path.join(item['source_dir'], "OK")
            else:
                target_dir = custom_dir
            os.makedirs(target_dir, exist_ok=True)

            # 決定副檔名
            if fmt_choice == "保持原格式":
                out_ext = item['orig_ext'] if item['orig_ext'] in ['.png', '.jpg', '.jpeg', '.webp', '.bmp'] else '.png'
            else:
                out_ext = f".{fmt_choice.lower()}"

            stem = sanitize_filename(item['name_var'].get())
            target_path = os.path.join(target_dir, f"{stem}{out_ext}")
            counter = 1
            while os.path.exists(target_path):
                target_path = os.path.join(target_dir, f"{stem}_{counter}{out_ext}")
                counter += 1

            # 影像處理（縮放 / 轉檔 / 畫質）
            img = Image.open(io.BytesIO(item['bytes']))
            if scale_choice != "原始尺寸 (100%)":
                ratio = int(scale_choice.split("%")[0].split("(")[-1]) / 100.0
                new_w = max(1, int(img.width * ratio))
                new_h = max(1, int(img.height * ratio))
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            if out_ext in ['.jpg', '.jpeg']:
                if img.mode in ('RGBA', 'LA', 'P'):
                    img = img.convert('RGB')
                img.save(target_path, format="JPEG", quality=int(quality_val))
            elif out_ext == '.webp':
                img.save(target_path, format="WEBP", quality=int(quality_val))
            elif out_ext == '.bmp':
                img.save(target_path, format="BMP")
            else:
                img.save(target_path, format="PNG")

            saved_count += 1
            pct = int((saved_count / total) * 100)
            safe_ui(progress.configure, value=pct)
            safe_ui(status_label.config, text=f"正在輸出圖片... ({saved_count}/{total})")

        safe_ui(status_label.config, text=f"輸出完成！共成功儲存 {saved_count} 張圖片。")
        msg_dest = "各原始文件資料夾內的「OK」資料夾" if mode == "ok_folder" else custom_dir
        safe_ui(messagebox.showinfo, "儲存完成", f"已成功輸出 {saved_count} 張圖片至：\n{msg_dest}")
    except Exception as e:
        safe_ui(status_label.config, text="輸出失敗")
        safe_ui(messagebox.showerror, "錯誤", f"輸出過程發生錯誤：\n{str(e)}")
    finally:
        safe_ui(update_control_buttons, False)

# ==================================
# UI 介面設計
# ==================================
window = tb.Window(title=APP_NAME, themename="cosmo", size=(1020, 960))
window.configure(bg=COLOR_BG)
window.resizable(True, True)

title_label = tk.Label(
    window,
    text="📄 文件圖片網格預覽與批次萃取工具",
    font=("Microsoft JhengHei UI", 15, "bold"),
    bg=COLOR_BG,
    fg="#3E423F"
)
title_label.pack(pady=6)

# 1. 檔案來源與執行控制區
drop_frame = tk.LabelFrame(
    window,
    text=" 📁 檔案來源設定（支援多選 PDF / DOCX / PPTX） ",
    bg=COLOR_DROP_BG,
    fg="#4A524E",
    font=("Microsoft JhengHei UI", 9, "bold"),
    padx=12,
    pady=8
)
drop_frame.pack(fill=tk.X, padx=20, pady=4)

top_btn_frame = tk.Frame(drop_frame, bg=COLOR_DROP_BG)
top_btn_frame.pack(fill=tk.X, pady=2)

file_btn = tk.Button(top_btn_frame, text="📁 選擇多個檔案", bg=COLOR_CARD, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 10), relief="groove", command=choose_files, width=16)
file_btn.pack(side=tk.LEFT, padx=3)

scan_btn = tk.Button(top_btn_frame, text="🚀 開始萃取預覽", bg=COLOR_PRIMARY, fg="#FFFFFF", font=("Microsoft JhengHei UI", 10, "bold"), relief="flat", command=start_scan_thread, width=16)
scan_btn.pack(side=tk.LEFT, padx=3)

pause_btn = tk.Button(top_btn_frame, text="⏸ 暫停", bg=COLOR_WARN, fg="#FFFFFF", font=("Microsoft JhengHei UI", 10, "bold"), relief="flat", command=toggle_pause, width=10, state="disabled")
pause_btn.pack(side=tk.LEFT, padx=3)

stop_btn = tk.Button(top_btn_frame, text="⏹ 停止/取消", bg=COLOR_DANGER, fg="#FFFFFF", font=("Microsoft JhengHei UI", 10, "bold"), relief="flat", command=request_stop, width=12, state="disabled")
stop_btn.pack(side=tk.LEFT, padx=3)

reset_btn = tk.Button(top_btn_frame, text="🗑️ 全部重置", bg="#8C8C8C", fg="#FFFFFF", font=("Microsoft JhengHei UI", 10, "bold"), relief="flat", command=reset_app, width=12)
reset_btn.pack(side=tk.RIGHT, padx=3)

source_label = tk.Label(drop_frame, text="尚未選擇來源檔案", font=("Microsoft JhengHei UI", 9, "bold"), bg=COLOR_DROP_BG, fg="#5A6560")
source_label.pack(anchor="w", padx=5, pady=(4, 2))

path_display_box = Text(drop_frame, height=3, font=("Consolas", 9), state="disabled", bg=COLOR_CARD, fg=COLOR_TEXT, bd=1, relief="solid")
path_display_box.pack(fill=tk.X, pady=2)

status_label = tk.Label(window, text="待命中", font=("Microsoft JhengHei UI", 10, "bold"), bg=COLOR_BG, fg=COLOR_SUCCESS)
status_label.pack(pady=1)

progress = tb.Progressbar(window, length=960, mode="determinate", bootstyle="secondary")
progress.pack(fill=tk.X, padx=20, pady=2)

# 工具列：全選、整批取消、整批重新命名
toolbar = tk.Frame(window, bg=COLOR_BG)
toolbar.pack(fill=tk.X, padx=20, pady=4)

select_all_btn = tk.Button(toolbar, text="全選", bg=COLOR_CARD, fg=COLOR_TEXT, relief="groove", command=select_all, width=8)
select_all_btn.pack(side=tk.LEFT, padx=3)

deselect_all_btn = tk.Button(toolbar, text="整批取消選取", bg=COLOR_CARD, fg=COLOR_TEXT, relief="groove", command=deselect_all, width=12)
deselect_all_btn.pack(side=tk.LEFT, padx=3)

clear_grid_btn = tk.Button(toolbar, text="清除預覽", bg=COLOR_CARD, fg="#A94442", relief="groove", command=clear_gallery, width=10)
clear_grid_btn.pack(side=tk.LEFT, padx=3)

tk.Label(toolbar, text="│ 整批改名：", bg=COLOR_BG, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 9, "bold")).pack(side=tk.LEFT, padx=(10, 2))
batch_name_entry = tk.Entry(toolbar, width=18, font=("Microsoft JhengHei UI", 9))
batch_name_entry.pack(side=tk.LEFT, padx=2)
batch_rename_btn = tk.Button(toolbar, text="套用 (如:總資料01)", bg=COLOR_PRIMARY, fg="#FFFFFF", relief="flat", command=apply_batch_rename, font=("Microsoft JhengHei UI", 9))
batch_rename_btn.pack(side=tk.LEFT, padx=4)

count_label = tk.Label(toolbar, text="共 0 張圖片 (已勾選: 0)", font=("Microsoft JhengHei UI", 10, "bold"), bg=COLOR_BG, fg=COLOR_TEXT)
count_label.pack(side=tk.RIGHT, padx=5)

# 2. 中間可滾動的網格相簿檢視區
gallery_outer_frame = tk.Frame(window, bg=COLOR_BG)
gallery_outer_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=4)

canvas = Canvas(gallery_outer_frame, bg=COLOR_CANVAS, highlightthickness=0)
scrollbar = Scrollbar(gallery_outer_frame, orient="vertical", command=canvas.yview)

grid_container = tk.Frame(canvas, bg=COLOR_CANVAS)
grid_container.bind(
    "<Configure>",
    lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
)

canvas.create_window((0, 0), window=grid_container, anchor="nw")
canvas.configure(yscrollcommand=scrollbar.set)

def _on_mousewheel(event):
    canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
canvas.bind_all("<MouseWheel>", _on_mousewheel)

canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

# 3. 下方輸出格式、畫質、位置設定區
bottom_frame = tk.LabelFrame(
    window,
    text=" 💾 輸出格式、畫質與位置設定 ",
    bg=COLOR_BG,
    fg="#5A615D",
    font=("Microsoft JhengHei UI", 9, "bold"),
    padx=10,
    pady=8
)
bottom_frame.pack(fill=tk.X, padx=20, pady=6)

opt_frame = tk.Frame(bottom_frame, bg=COLOR_BG)
opt_frame.pack(fill=tk.X, pady=2)

tk.Label(opt_frame, text="輸出格式：", bg=COLOR_BG, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
format_var = tk.StringVar(value="保持原格式")
format_combo = tb.Combobox(opt_frame, textvariable=format_var, values=["保持原格式", "PNG", "JPG", "WEBP", "BMP"], state="readonly", width=13)
format_combo.pack(side=tk.LEFT, padx=(2, 15))

tk.Label(opt_frame, text="尺寸比例：", bg=COLOR_BG, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
scale_var = tk.StringVar(value="原始尺寸 (100%)")
scale_combo = tb.Combobox(opt_frame, textvariable=scale_var, values=["原始尺寸 (100%)", "較大 (75%)", "中等 (50%)", "縮圖 (25%)"], state="readonly", width=16)
scale_combo.pack(side=tk.LEFT, padx=(2, 15))

tk.Label(opt_frame, text="畫質 (JPG/WEBP)：", bg=COLOR_BG, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 9)).pack(side=tk.LEFT)
quality_scale = tk.Scale(opt_frame, from_=10, to=100, orient=tk.HORIZONTAL, bg=COLOR_BG, fg=COLOR_TEXT, highlightthickness=0, length=150)
quality_scale.set(90)
quality_scale.pack(side=tk.LEFT, padx=4)

out_mode_frame = tk.Frame(bottom_frame, bg=COLOR_BG)
out_mode_frame.pack(fill=tk.X, pady=4)

output_mode_var = tk.StringVar(value="ok_folder")
rb_ok = tk.Radiobutton(out_mode_frame, text="在原始文件資料夾建立「OK」資料夾輸出", variable=output_mode_var, value="ok_folder", bg=COLOR_BG, fg=COLOR_TEXT, command=on_output_mode_change, font=("Microsoft JhengHei UI", 9))
rb_ok.pack(side=tk.LEFT, padx=(0, 12))

rb_custom = tk.Radiobutton(out_mode_frame, text="瀏覽選擇輸出資料夾", variable=output_mode_var, value="custom", bg=COLOR_BG, fg=COLOR_TEXT, command=on_output_mode_change, font=("Microsoft JhengHei UI", 9))
rb_custom.pack(side=tk.LEFT, padx=(0, 8))

folder_btn = tk.Button(out_mode_frame, text="📁 瀏覽資料夾", bg=COLOR_CARD, fg=COLOR_TEXT, font=("Microsoft JhengHei UI", 9), relief="groove", command=choose_output_folder, state="disabled")
folder_btn.pack(side=tk.LEFT, padx=4)

save_btn = tk.Button(out_mode_frame, text="💾 開始輸出已勾選圖片", bg=COLOR_SUCCESS, fg="#FFFFFF", font=("Microsoft JhengHei UI", 10, "bold"), relief="flat", command=start_save_thread, width=24)
save_btn.pack(side=tk.RIGHT, padx=4)

output_path_box = Text(bottom_frame, height=2, font=("Consolas", 9), state="disabled", bg=COLOR_CARD, fg=COLOR_TEXT, bd=1, relief="solid")
output_path_box.pack(fill=tk.X, pady=2)
on_output_mode_change()

window.after(30, process_ui_queue)
window.mainloop()
