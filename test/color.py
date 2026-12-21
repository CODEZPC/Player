import tkinter as tk
from PIL import ImageGrab, Image, ImageTk
import colorsys


class ColorPicker:
    def __init__(self, root):
        self.root = root
        self.root.title("屏幕取色器")
        self.root.geometry("400x520")
        self.root.resizable(False, False)
        self.root.configure(bg='#f5f5f5')

        self.current_rgb = (255, 255, 255)
        self.history = []
        self.picking = False
        self._overlay_result = None

        self._build_ui()
        self.set_color((255, 255, 255))
        self.root.after(100, self.refresh_history)

    # ---------------- UI ----------------
    def _build_ui(self):
        # 预览区
        preview_frame = tk.Frame(self.root, bg='#f5f5f5', padx=12, pady=12)
        preview_frame.pack(fill=tk.X)

        self.preview = tk.Label(preview_frame, width=6, height=3,
                                bg='white', relief=tk.SOLID, bd=2)
        self.preview.pack(side=tk.LEFT, padx=(0, 12))

        info = tk.Frame(preview_frame, bg='#f5f5f5')
        info.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.hex_var = tk.StringVar()
        self.rgb_var = tk.StringVar()
        self.hsl_var = tk.StringVar()

        for i, (label, var) in enumerate([('HEX', self.hex_var),
                                          ('RGB', self.rgb_var),
                                          ('HSL', self.hsl_var)]):
            tk.Label(info, text=label, bg='#f5f5f5', width=4, anchor='w',
                     font=('Arial', 9)).grid(row=i, column=0, sticky='w', pady=1)
            tk.Entry(info, textvariable=var, font=('Consolas', 10),
                     relief=tk.FLAT, bg='white', width=24
                     ).grid(row=i, column=1, sticky='we', pady=1)

        # 按钮
        btn_frame = tk.Frame(self.root, bg='#f5f5f5', padx=12, pady=6)
        btn_frame.pack(fill=tk.X)

        tk.Button(btn_frame, text='🎯 开始取色', command=self.start_pick,
                  bg='#4CAF50', fg='white', font=('Arial', 11, 'bold'),
                  relief=tk.FLAT, cursor='hand2', padx=12, pady=8,
                  activebackground='#45a049'
                  ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        tk.Button(btn_frame, text='📋 复制 HEX', command=self.copy_color,
                  bg='#e0e0e0', font=('Arial', 10), relief=tk.FLAT,
                  cursor='hand2', padx=12, pady=8
                  ).pack(side=tk.LEFT, padx=(8, 0))

        # 历史记录
        hist_frame = tk.LabelFrame(self.root, text=' 历史记录 (点击可复用) ',
                                   bg='#f5f5f5', font=('Arial', 9),
                                   padx=6, pady=6)
        hist_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))

        self.hist_canvas = tk.Canvas(hist_frame, bg='white', highlightthickness=0)
        self.hist_canvas.pack(fill=tk.BOTH, expand=True)
        self.hist_canvas.bind('<Configure>', lambda e: self.refresh_history())

    # ---------------- 取色流程 ----------------
    def start_pick(self):
        if self.picking:
            return
        self.picking = True
        self.root.withdraw()                 # 隐藏主窗，避免挡住屏幕
        self.root.after(200, self._show_overlay)

    def _show_overlay(self):
        # 1) 抓全屏截图
        screenshot = ImageGrab.grab()
        screen_w, screen_h = screenshot.size

        # 2) 覆盖窗口：直接把截图当作背景显示，视觉无遮挡、
        #    同时能捕获鼠标事件（比半透明窗口更准确）
        overlay = tk.Toplevel(self.root)
        overlay.overrideredirect(True)
        overlay.geometry(f'{screen_w}x{screen_h}+0+0')
        overlay.attributes('-topmost', True)

        tk_screen = ImageTk.PhotoImage(screenshot)
        canvas = tk.Canvas(overlay, width=screen_w, height=screen_h,
                           highlightthickness=0, cursor='crosshair', bg='black')
        canvas.pack(fill=tk.BOTH, expand=True)
        canvas.create_image(0, 0, anchor='nw', image=tk_screen)
        canvas.image = tk_screen          # 防止被垃圾回收

        MAG_SIZE = 8                       # 采样半径(像素)
        MAG_ZOOM = 12                      # 放大倍数
        MAG_DIM = MAG_SIZE * 2 * MAG_ZOOM  # 放大镜边长
        self._tk_zoom = None

        def get_color(x, y):
            x = max(0, min(screen_w - 1, x))
            y = max(0, min(screen_h - 1, y))
            return screenshot.getpixel((x, y))[:3]

        def draw(x, y):
            canvas.delete('overlay')

            # 十字准星
            canvas.create_line(x - 15, y, x + 15, y, fill='#FF0000',
                               width=1, tags='overlay')
            canvas.create_line(x, y - 15, x, y + 15, fill='#FF0000',
                               width=1, tags='overlay')
            canvas.create_rectangle(x - 5, y - 5, x + 5, y + 5,
                                    outline='#FF0000', width=1, tags='overlay')

            # 采样区域
            x1, y1 = max(0, x - MAG_SIZE), max(0, y - MAG_SIZE)
            x2, y2 = min(screen_w, x + MAG_SIZE), min(screen_h, y + MAG_SIZE)
            crop = screenshot.crop((x1, y1, x2, y2))
            zoomed_w, zoomed_h = (x2 - x1) * MAG_ZOOM, (y2 - y1) * MAG_ZOOM
            zoomed = crop.resize((zoomed_w, zoomed_h), Image.NEAREST)
            tk_zoom = ImageTk.PhotoImage(zoomed)
            self._tk_zoom = tk_zoom

            # 放大镜位置（靠近鼠标但不越界）
            mag_x = x + 25
            mag_y = y + 25
            if mag_x + zoomed_w > screen_w:
                mag_x = x - zoomed_w - 25
            if mag_y + zoomed_h + 40 > screen_h:
                mag_y = y - zoomed_h - 40
            mag_x = max(0, mag_x)
            mag_y = max(0, mag_y)

            # 放大镜底板
            canvas.create_rectangle(mag_x - 3, mag_y - 3,
                                    mag_x + zoomed_w + 3, mag_y + zoomed_h + 36,
                                    fill='#000000', outline='#FFFFFF',
                                    width=2, tags='overlay')
            canvas.create_image(mag_x, mag_y, anchor='nw', image=tk_zoom,
                                tags='overlay')

            # 当前像素高亮
            cx = mag_x + (x - x1) * MAG_ZOOM + MAG_ZOOM // 2
            cy = mag_y + (y - y1) * MAG_ZOOM + MAG_ZOOM // 2
            canvas.create_rectangle(cx - MAG_ZOOM // 2, cy - MAG_ZOOM // 2,
                                    cx + MAG_ZOOM // 2, cy + MAG_ZOOM // 2,
                                    outline='#FF0000', width=2, tags='overlay')

            # 颜色信息条
            r, g, b = get_color(x, y)
            hex_color = f'#{r:02X}{g:02X}{b:02X}'
            bar_y = mag_y + zoomed_h
            canvas.create_rectangle(mag_x, bar_y, mag_x + zoomed_w, bar_y + 30,
                                    fill=hex_color, outline='#FFFFFF', width=1,
                                    tags='overlay')
            fg = '#FFFFFF' if (r + g + b) < 384 else '#000000'
            canvas.create_text(mag_x + zoomed_w // 2, bar_y + 15, text=hex_color,
                               fill=fg, font=('Consolas', 11, 'bold'),
                               tags='overlay')

            # 顶部提示
            canvas.create_rectangle(0, 0, 340, 40, fill='#000000',
                                    outline='', tags='overlay')
            canvas.create_text(12, 20, anchor='w',
                               text='左键点击取色 · 右键 / ESC 取消',
                               fill='#FFFFFF', font=('Arial', 10),
                               tags='overlay')

        def on_move(event):
            draw(event.x, event.y)

        def on_click(event):
            self._overlay_result = get_color(event.x, event.y)
            overlay.destroy()

        def on_cancel(event=None):
            self._overlay_result = None
            overlay.destroy()

        canvas.bind('<Motion>', on_move)
        canvas.bind('<Button-1>', on_click)
        canvas.bind('<Button-3>', on_cancel)
        overlay.bind('<Escape>', on_cancel)
        canvas.bind('<Escape>', on_cancel)

        overlay.focus_force()
        overlay.grab_set()

        # 初始位置
        try:
            px, py = overlay.winfo_pointerxy()
            draw(px, py)
        except Exception:
            pass

        overlay.wait_window()

        self.root.deiconify()
        self.picking = False
        if self._overlay_result:
            self.set_color(self._overlay_result)

    # ---------------- 颜色处理 ----------------
    def set_color(self, rgb):
        r, g, b = rgb[:3]
        hex_color = f'#{r:02X}{g:02X}{b:02X}'.upper()
        self.current_rgb = (r, g, b)

        self.hex_var.set(hex_color)
        self.rgb_var.set(f'{r}, {g}, {b}')

        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        self.hsl_var.set(f'{h * 360:.0f}°, {s * 100:.0f}%, {l * 100:.0f}%')

        self.preview.config(bg=hex_color)

        # 更新历史：去重后放到最前
        self.history = [h for h in self.history if h[1] != hex_color]
        self.history.insert(0, ((r, g, b), hex_color))
        if len(self.history) > 40:
            self.history.pop()
        self.refresh_history()

    def refresh_history(self):
        c = self.hist_canvas
        c.delete('all')
        w = c.winfo_width()
        h = c.winfo_height()
        if w <= 1 or h <= 1:
            return

        cell, gap = 34, 4
        cols = max(1, (w - gap) // (cell + gap))

        for i, (rgb, hex_color) in enumerate(self.history):
            row, col = i // cols, i % cols
            x = gap + col * (cell + gap)
            y = gap + row * (cell + gap)
            if y + cell > h:
                break

            item = c.create_rectangle(x, y, x + cell, y + cell,
                                      fill=hex_color, outline='#DDDDDD')
            c.tag_bind(item, '<Button-1>',
                       lambda e, r=rgb: self.set_color(r))
            c.tag_bind(item, '<Enter>',
                       lambda e, it=item: c.itemconfig(it, outline='#333333', width=2))
            c.tag_bind(item, '<Leave>',
                       lambda e, it=item: c.itemconfig(it, outline='#DDDDDD', width=1))

    def copy_color(self):
        hex_color = self.hex_var.get()
        self.root.clipboard_clear()
        self.root.clipboard_append(hex_color)
        self.root.title(f'屏幕取色器 - 已复制 {hex_color}')
        self.root.after(1500, self._restore_title)

    def _restore_title(self):
        try:
            if self.root.winfo_exists():
                self.root.title('屏幕取色器')
        except tk.TclError:
            pass


if __name__ == '__main__':
    root = tk.Tk()
    app = ColorPicker(root)
    root.mainloop()