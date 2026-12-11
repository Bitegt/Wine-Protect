#!/usr/bin/env python3
import os
import sys
import shutil
import subprocess
import hashlib
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GdkPixbuf, GLib

# Запрет запуска от root
if os.geteuid() == 0:
    dialog = Gtk.MessageDialog(
        flags=0,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.OK,
        text="Ошибка безопасности",
    )
    dialog.format_secondary_text(
        "Запуск Wine Protect от имени суперпользователя (root) запрещен!"
    )
    dialog.run()
    dialog.destroy()
    sys.exit(1)

BASE_PREFIX_DIR = os.path.expanduser("~/.local/share/wine-protect")
ICON_PATH = "/usr/share/pixmaps/wine-protect.png"


class WineProtectWindow(Gtk.Window):
    def __init__(self, initial_file=None):
        super().__init__(title="Wine Protect - Xshelf OS")
        self.set_border_width(15)
        self.set_default_size(480, 340)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_resizable(False)

        if os.path.exists(ICON_PATH):
            self.set_icon_from_file(ICON_PATH)

        self.selected_file = initial_file if initial_file and os.path.isfile(initial_file) else None

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(vbox)

        # Шапка с иконкой и заголовком
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        if os.path.exists(ICON_PATH):
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(ICON_PATH, 48, 48, True)
            img = Gtk.Image.new_from_pixbuf(pixbuf)
            header_box.pack_start(img, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lbl_title = Gtk.Label()
        lbl_title.set_markup("<b><big>Wine Protect</big></b>")
        lbl_title.set_halign(Gtk.Align.START)
        lbl_sub = Gtk.Label(label="Изолированный запуск Windows-приложений")
        lbl_sub.set_halign(Gtk.Align.START)
        title_box.pack_start(lbl_title, False, False, 0)
        title_box.pack_start(lbl_sub, False, False, 0)
        header_box.pack_start(title_box, True, True, 0)
        vbox.pack_start(header_box, False, False, 0)

        vbox.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # Выбор файла
        file_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.file_entry = Gtk.Entry()
        self.file_entry.set_editable(False)
        self.file_entry.set_placeholder_text("Выберите .exe или .msi файл...")
        if self.selected_file:
            self.file_entry.set_text(os.path.abspath(self.selected_file))

        btn_browse = Gtk.Button(label="Обзор...")
        btn_browse.connect("clicked", self.on_browse_clicked)
        file_box.pack_start(self.file_entry, True, True, 0)
        file_box.pack_start(btn_browse, False, False, 0)
        vbox.pack_start(file_box, False, False, 0)

        # Настройки изоляции
        frame = Gtk.Frame(label=" Параметры песочницы ")
        opts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        opts_box.set_border_width(10)
        frame.add(opts_box)

        self.chk_firejail = Gtk.CheckButton(label="Включить изоляцию Firejail (--private)")
        self.chk_firejail.set_active(True)
        self.chk_firejail.set_tooltip_text("Скрывает домашнюю директорию пользователя от программы")

        self.chk_nonet = Gtk.CheckButton(label="Отключить доступ в интернет (--net=none)")
        self.chk_nonet.set_active(True)
        self.chk_nonet.set_tooltip_text("Полностью блокирует сетевую активность приложения")

        self.chk_prefix = Gtk.CheckButton(label="Использовать отдельный WINEPREFIX")
        self.chk_prefix.set_active(True)
        self.chk_prefix.set_tooltip_text(f"Изолированное окружение в {BASE_PREFIX_DIR}")

        opts_box.pack_start(self.chk_firejail, False, False, 0)
        opts_box.pack_start(self.chk_nonet, False, False, 0)
        opts_box.pack_start(self.chk_prefix, False, False, 0)
        vbox.pack_start(frame, False, False, 0)

        # Кнопки управления
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        btn_clean = Gtk.Button(label="Очистить песочницы")
        btn_clean.connect("clicked", self.on_clean_clicked)
        btn_box.pack_start(btn_clean, False, False, 0)

        self.btn_run = Gtk.Button(label="Запустить безопасно")
        self.btn_run.get_style_context().add_class("suggested-action")
        self.btn_run.connect("clicked", self.on_run_clicked)
        btn_box.pack_end(self.btn_run, False, False, 0)

        vbox.pack_end(btn_box, False, False, 0)

    def on_browse_clicked(self, widget):
        dialog = Gtk.FileChooserDialog(
            title="Выберите исполняемый файл Windows",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN, Gtk.ResponseType.OK
        )

        filter_win = Gtk.FileFilter()
        filter_win.set_name("Windows исполняемые файлы (*.exe, *.msi)")
        filter_win.add_pattern("*.exe")
        filter_win.add_pattern("*.EXE")
        filter_win.add_pattern("*.msi")
        filter_win.add_pattern("*.MSI")
        dialog.add_filter(filter_win)

        filter_all = Gtk.FileFilter()
        filter_all.set_name("Все файлы")
        filter_all.add_pattern("*")
        dialog.add_filter(filter_all)

        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            self.selected_file = dialog.get_filename()
            self.file_entry.set_text(os.path.abspath(self.selected_file))
        dialog.destroy()

    def on_clean_clicked(self, widget):
        if not os.path.exists(BASE_PREFIX_DIR):
            self.show_info("Очистка", "Директория песочниц уже пуста.")
            return

        confirm = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.YES_NO,
            text="Удалить все песочницы Wine Protect?",
        )
        confirm.format_secondary_text(
            f"Будут безвозвратно удалены все файлы и префиксы в:\n{BASE_PREFIX_DIR}"
        )
        res = confirm.run()
        confirm.destroy()

        if res == Gtk.ResponseType.YES:
            try:
                shutil.rmtree(BASE_PREFIX_DIR)
                self.show_info("Готово", "Все песочницы успешно очищены.")
            except Exception as e:
                self.show_error("Ошибка очистки", str(e))

    def on_run_clicked(self, widget):
        if not self.selected_file or not os.path.isfile(self.selected_file):
            self.show_error("Файл не выбран", "Пожалуйста, выберите корректный .exe или .msi файл.")
            return

        abs_file = os.path.abspath(self.selected_file)
        file_dir = os.path.dirname(abs_file)
        file_name = os.path.basename(abs_file)

        env = os.environ.copy()
        # Отключаем создание ярлыков в меню системы
        env["WINEDLLOVERRIDES"] = "winemenubuilder.exe=d"

        # Настройка изолированного WINEPREFIX
        if self.chk_prefix.get_active():
            file_hash = hashlib.md5(abs_file.encode("utf-8")).hexdigest()[:8]
            prefix_path = os.path.join(BASE_PREFIX_DIR, f"sandbox_{file_hash}")
            os.makedirs(prefix_path, exist_ok=True)
            env["WINEPREFIX"] = prefix_path
            sandbox_file = os.path.join(prefix_path, file_name)
            shutil.copy2(abs_file, sandbox_file)
            abs_file = os.path.join(os.path.expanduser("~"), file_name)
            file_dir = prefix_path

        cmd = []

        # Настройка Firejail
        if self.chk_firejail.get_active():
            cmd.extend(["firejail", "--noprofile", f"--private={prefix_path}"])
            # Разрешаем доступ к каталогу с запускаемым файлом (только чтение) и к WINEPREFIX
            cmd.append(f"--whitelist={file_dir}")
            if not self.chk_prefix.get_active():
                env["WINEPREFIX"] = os.path.expanduser("~/.wine")
            if self.chk_nonet.get_active():
                cmd.append("--net=none")
        elif self.chk_nonet.get_active():
            # Если галочка firejail снята, но сеть отключить нужно
            cmd.extend(["firejail", "--noprofile", "--net=none"])

        # Команда запуска в зависимости от расширения
        if abs_file.lower().endswith(".msi"):
            cmd.extend(["wine", "msiexec", "/i", abs_file])
        else:
            cmd.extend(["wine", abs_file])

        try:
            subprocess.Popen(cmd, env=env, cwd=file_dir, start_new_session=True)
            self.destroy()
            Gtk.main_quit()
        except Exception as e:
            self.show_error("Ошибка запуска", f"Не удалось запустить процесс:\n{e}")

    def show_info(self, title, text):
        d = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text=title
        )
        d.format_secondary_text(text)
        d.run()
        d.destroy()

    def show_error(self, title, text):
        d = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=title
        )
        d.format_secondary_text(text)
        d.run()
        d.destroy()


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    win = WineProtectWindow(initial_file=target)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
