package org.callofrecomp;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.view.Gravity;
import android.widget.ImageView;
import android.widget.ScrollView;
import android.os.Bundle;
import android.provider.DocumentsContract;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.view.View;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public final class LauncherActivity extends Activity {
    private TextView status;
    /** Voluntary donation page; nothing in the app is unlocked by it. */
    static final String DONATE_URL = "https://ko-fi.com/yosoydreamy";
    /** The only official source of the app. */
    static final String PROJECT_URL = "https://github.com/Dr3amyBerry/callofrecomp";
    private static boolean alteredShown;  // once per app start
    private Button play, choose, choosePackage, mods;
    private boolean importing;
    public static File originals(Context c) { return new File(c.getExternalFilesDir(null), "originals"); }
    /** Private folder of the selected game: saves, settings and log. */
    public static File profile(Context c) { return profile(c, game(c)); }
    static File profile(Context c, Game game) { return new File(c.getFilesDir(), game.profile); }
    /** The game that Play starts; remembered between runs. */
    static Game game(Context c) {
        return Game.of(c.getSharedPreferences("launcher", MODE_PRIVATE).getString("game", Game.COD1.id));
    }
    private void select(Game game) {
        // commit: Play may restart the process right after this
        getSharedPreferences("launcher", MODE_PRIVATE).edit().putString("game", game.id).commit();
    }
    private static android.content.SharedPreferences store(Context c) { return c.getSharedPreferences("launcher", MODE_PRIVATE); }
    /** Folder with one subfolder per mod of {@code game}. */
    static File mods(Context c, Game game) { return new File(c.getExternalFilesDir(null), "mods/" + game.id); }
    /** Chosen mod of the selected game, "" for none (also when its folder is gone). */
    static String mod(Context c) {
        Game game = game(c);
        String name = store(c).getString("mod_" + game.id, "");
        return !name.isEmpty() && new File(mods(c, game), name).isDirectory() ? name : "";
    }
    private void selectMod(String name) { store(this).edit().putString("mod_" + game(this).id, name).commit(); }
    /** Mission for the next start only: reopening the game must not begin it again. */
    static boolean hasStartMap(Context c) { return store(c).contains("start_map"); }
    static String takeStartMap(Context c) {
        String map = store(c).getString("start_map", null);
        if (map != null) store(c).edit().remove("start_map").commit();
        return map;
    }
    static int performanceMode(Context context) {
        ActivityManager manager = (ActivityManager)context.getSystemService(Context.ACTIVITY_SERVICE);
        int fallback = manager != null && manager.isLowRamDevice() ? 1 : 0;
        int mode = context.getSharedPreferences("graphics", MODE_PRIVATE).getInt("mode", fallback);
        return mode >= 0 && mode <= 2 ? mode : fallback;
    }

    private static final int SAND = Look.SAND, MUTED = Look.MUTED, ACCENT = Look.ACCENT, PANEL = Look.PANEL,
        KOFI = Color.rgb(255, 94, 91);
    private View statusDot, installHeader, installRow;
    private final Button[] games = new Button[Game.values().length];
    private TextView changeFiles;
    private boolean showInstall;
    /** Never wrap: shrink the text to fit one line instead. */
    private static void oneLine(TextView t, int maxSp) {
        t.setMaxLines(1);
        t.setAutoSizeTextTypeUniformWithConfiguration(8, maxSp, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
    }
    private int dp(float v) { return Math.round(v * getResources().getDisplayMetrics().density); }
    private static GradientDrawable rounded(int fill, int radius, int stroke) { return Look.rounded(fill, radius, stroke); }
    private Button button(String text, int fill, int textColor, int sizeSp, boolean bold) {
        Button b = new Button(this);
        b.setText(text); b.setTextColor(textColor); b.setTextSize(sizeSp); b.setAllCaps(false);
        if (bold) b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(rounded(fill, dp(14), 0));
        b.setStateListAnimator(null);
        oneLine(b, sizeSp);
        return b;
    }
    private TextView section(String text) { return Look.section(this, text); }
    private LinearLayout row(Button... buttons) {
        LinearLayout r = new LinearLayout(this); r.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < buttons.length; i++) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(48), 1);
            if (i > 0) lp.leftMargin = dp(8);
            r.addView(buttons[i], lp);
        }
        return r;
    }
    private LinearLayout.LayoutParams spaced(int w, int h, int topDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(w, h);
        lp.topMargin = dp(topDp);
        return lp;
    }
    private String appVersion() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
        catch (Exception e) { return "?"; }
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(20), dp(28), dp(20), dp(28));
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true); scroll.setClipToPadding(true);
        GradientDrawable background = Look.background();
        scroll.setBackground(background);
        scroll.addView(layout);
        // Android 15+ draws apps edge to edge: keep the content clear of the status and navigation bars
        // (the background still runs behind them). Older versions report zero insets here.
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            int l, t, r, b;
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets i = insets.getInsets(android.view.WindowInsets.Type.systemBars()
                    | android.view.WindowInsets.Type.displayCutout());
                l = i.left; t = i.top; r = i.right; b = i.bottom;
            } else {
                l = insets.getSystemWindowInsetLeft(); t = insets.getSystemWindowInsetTop();
                r = insets.getSystemWindowInsetRight(); b = insets.getSystemWindowInsetBottom();
            }
            // Pad the scroll view itself (clipping to the padding) so scrolled content never slides
            // under the bars, while its background still fills behind them.
            v.setPadding(l, t, r, b);
            return insets;
        });

        // Header: original reticle mark, title and version.
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL); header.setGravity(Gravity.CENTER_VERTICAL);
        ImageView mark = new ImageView(this);
        int markId = getResources().getIdentifier("ic_launcher_foreground", "drawable", LoadingScreen.RESOURCES);
        if (markId != 0) mark.setImageResource(markId);
        int markBgId = getResources().getIdentifier("ic_launcher_background", "drawable", LoadingScreen.RESOURCES);
        if (markBgId != 0) mark.setBackgroundResource(markBgId);
        else mark.setBackground(rounded(Color.rgb(46, 53, 36), dp(18), 0));
        mark.setOutlineProvider(new android.view.ViewOutlineProvider() {
            @Override public void getOutline(View v, android.graphics.Outline o) {
                o.setRoundRect(0, 0, v.getWidth(), v.getHeight(), dp(18));
            }
        });
        mark.setClipToOutline(true); mark.setElevation(dp(4));
        header.addView(mark, new LinearLayout.LayoutParams(dp(68), dp(68)));
        LinearLayout titles = new LinearLayout(this); titles.setOrientation(LinearLayout.VERTICAL);
        titles.setPadding(dp(14), 0, 0, 0);
        TextView title = new TextView(this); title.setText("CallofRecomp");
        title.setTextSize(28); title.setTypeface(Typeface.DEFAULT_BOLD); title.setTextColor(SAND); oneLine(title, 28);
        TextView subtitle = new TextView(this);
        subtitle.setText(UiText.t("Call of Duty y su expansión · versión ", "Call of Duty and its expansion · version ") + appVersion());
        subtitle.setTextColor(MUTED); subtitle.setTextSize(14); oneLine(subtitle, 14);
        titles.addView(title); titles.addView(subtitle);
        header.addView(titles);
        layout.addView(header);

        // Game selector: both games are always listed; the status card says what is missing.
        String asked = getIntent().getStringExtra("game");
        if (asked != null) select(Game.of(asked));
        layout.addView(section(UiText.t("Juego", "Game")), spaced(-1, -2, 22));
        for (Game game : Game.values()) {
            games[game.ordinal()] = button(game.title, PANEL, Color.WHITE, 16, false);
            games[game.ordinal()].setOnClickListener(v -> {
                if (importing) return;
                select(game); showInstall = false; refresh();
            });
        }
        LinearLayout gameRow = new LinearLayout(this); gameRow.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < games.length; i++) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(58), 1);
            if (i > 0) lp.leftMargin = dp(8);
            gameRow.addView(games[i], lp);
        }
        layout.addView(gameRow, spaced(-1, -2, 8));

        // Status card.
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL); card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(16), dp(14), dp(16), dp(14));
        card.setBackground(rounded(Look.CARD, dp(14), Look.EDGE));
        statusDot = new View(this);
        card.addView(statusDot, new LinearLayout.LayoutParams(dp(12), dp(12)));
        status = new TextView(this); status.setTextColor(Color.rgb(230, 226, 210)); status.setTextSize(15);
        status.setPadding(dp(12), 0, 0, 0);
        card.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        layout.addView(card, spaced(-1, -2, 14));

        play = button(UiText.t("Jugar", "Play"), ACCENT, Color.WHITE, 22, true);
        play.setOnClickListener(v -> { if (!importing && Installation.valid(originals(this), game(this))) startGame(); });
        layout.addView(play, spaced(-1, dp(68), 18));
        mods = button("", PANEL, Color.WHITE, 14, false);
        mods.setOnClickListener(v -> { if (!importing) chooseMod(); });
        layout.addView(mods, spaced(-1, dp(48), 8));

        // Graphics quality as a segmented control. Stored index: 0 balanced, 1 light, 2 high.
        layout.addView(section(UiText.t("Calidad gráfica", "Graphics quality")), spaced(-1, -2, 22));
        LinearLayout quality = new LinearLayout(this); quality.setOrientation(LinearLayout.HORIZONTAL);
        String[] names = {UiText.t("Ligero", "Light"), UiText.t("Equilibrado", "Balanced"), UiText.t("Alta", "High")};
        int[] modes = {1, 0, 2};
        Button[] options = new Button[3];
        for (int i = 0; i < 3; i++) {
            int mode = modes[i];
            options[i] = button(names[i], PANEL, Color.WHITE, 14, false);
            options[i].setOnClickListener(v -> {
                getSharedPreferences("graphics", MODE_PRIVATE).edit().putInt("mode", mode).apply();
                for (int k = 0; k < 3; k++) Look.option(options[k], modes[k] == mode);
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(46), 1);
            if (i > 0) lp.leftMargin = dp(8);
            quality.addView(options[i], lp);
        }
        for (int k = 0; k < 3; k++) Look.option(options[k], modes[k] == performanceMode(this));
        layout.addView(quality, spaced(-1, -2, 8));
        TextView qualityHint = new TextView(this);
        qualityHint.setText(UiText.t("Ligero: más fluido · Alta: resolución nativa",
                                     "Light: smoother · High: native resolution"));
        qualityHint.setTextColor(MUTED); qualityHint.setTextSize(12); oneLine(qualityHint, 12);
        layout.addView(qualityHint, spaced(-1, -2, 6));

        installHeader = section(UiText.t("Instalación", "Installation"));
        layout.addView(installHeader, spaced(-1, -2, 22));
        choose = button(UiText.t("Elegir carpeta", "Choose folder"), PANEL, Color.WHITE, 14, false);
        choose.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION), 1));
        choosePackage = button(UiText.t("Importar .codpack", "Import .codpack"), PANEL, Color.WHITE, 14, false);
        choosePackage.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), 2));
        installRow = row(choose, choosePackage);
        layout.addView(installRow, spaced(-1, -2, 8));

        layout.addView(section(UiText.t("Registro y ajustes", "Log and settings")), spaced(-1, -2, 22));
        Button log = button(UiText.t("Ver", "View"), PANEL, Color.WHITE, 14, false);
        log.setOnClickListener(v -> showLog());
        Button saveLog = button(UiText.t("Guardar", "Save"), PANEL, Color.WHITE, 14, false);
        saveLog.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("text/plain")
            .putExtra(Intent.EXTRA_TITLE, "callofrecomp-log.txt"), 3));
        Button shareLog = button(UiText.t("Compartir", "Share"), PANEL, Color.WHITE, 14, false);
        shareLog.setOnClickListener(v -> startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND)
            .setType("text/plain").putExtra(Intent.EXTRA_SUBJECT, "CallofRecomp log")
            .putExtra(Intent.EXTRA_TEXT, logReport(60000)), UiText.t("Compartir registro", "Share log"))));
        layout.addView(row(log, saveLog, shareLog), spaced(-1, -2, 8));
        Button settings = button("⚙  " + UiText.t("Ajustes: mando, FPS y pantalla", "Settings: controller, FPS and display"),
            PANEL, Color.WHITE, 14, false);
        settings.setOnClickListener(v -> new SettingsPanel(this, null));
        layout.addView(settings, spaced(-1, dp(48), 8));

        Button donate = button("☕  " + UiText.t("Cómprame un café en Ko-fi", "Buy me a coffee on Ko-fi"), KOFI, Color.WHITE, 15, true);
        donate.setOnClickListener(v -> open(DONATE_URL));
        layout.addView(donate, spaced(-1, dp(52), 26));

        // Installed: the import buttons hide behind this link so they do not confuse.
        changeFiles = new TextView(this);
        changeFiles.setText(UiText.t("Cambiar archivos del juego", "Change game files"));
        changeFiles.setTextColor(SAND); changeFiles.setTextSize(13); changeFiles.setGravity(Gravity.CENTER);
        changeFiles.setPaintFlags(changeFiles.getPaintFlags() | android.graphics.Paint.UNDERLINE_TEXT_FLAG);
        changeFiles.setPadding(0, dp(8), 0, dp(8));
        changeFiles.setOnClickListener(v -> { showInstall = true; refresh(); });
        layout.addView(changeFiles, spaced(-1, -2, 14));

        TextView footer = new TextView(this);
        footer.setText(UiText.t("Necesitas tu copia de cada juego · no se incluyen archivos",
                                "Requires your own copy of each game · no game files included"));
        footer.setTextColor(MUTED); footer.setTextSize(12); footer.setGravity(Gravity.CENTER); oneLine(footer, 12);
        layout.addView(footer, spaced(-1, -2, 14));
        TextView credits = new TextView(this);
        credits.setText(UiText.t("Hecho con ♥ por Dreamy · Rigor Core", "Made with ♥ by Dreamy · Rigor Core"));
        credits.setTextColor(SAND); credits.setTextSize(13); credits.setGravity(Gravity.CENTER);
        credits.setTypeface(Typeface.DEFAULT_BOLD); oneLine(credits, 13);
        layout.addView(credits, spaced(-1, -2, 6));
        setContentView(scroll); refresh();
        if (Authenticity.altered(this) && !alteredShown) showAltered(); else showWelcome();
        checkForUpdate();
    }
    /** With a mod that brings missions, asks for one: its PC shortcuts do that, the game's menu does not list them. */
    private void startGame() {
        store(this).edit().remove("start_map").commit();
        String mod = mod(this);
        if (mod.isEmpty()) { GameActivity.launch(this); return; }
        File folder = new File(mods(this, game(this)), mod);
        new Thread(() -> {
            List<String> maps = Mods.missions(folder);
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                if (maps.isEmpty()) { GameActivity.launch(this); return; }
                List<String> shown = new ArrayList<>(maps);
                shown.add(0, UiText.t("Menú del juego (cargar partida)", "Game menu (load a save)"));
                new AlertDialog.Builder(this).setTitle(mod)
                    .setItems(shown.toArray(new String[0]), (d, i) -> {
                        if (i > 0) store(this).edit().putString("start_map", maps.get(i - 1)).commit();
                        GameActivity.launch(this);
                    }).setNegativeButton(UiText.t("Cancelar", "Cancel"), null).show();
            });
        }, "mod-missions").start();
    }
    private void chooseMod() {
        List<String> names = Mods.installed(mods(this, game(this)));
        String current = mod(this);
        List<String> shown = new ArrayList<>(names);
        shown.add(0, UiText.t("Sin mod", "No mod"));
        AlertDialog.Builder dialog = new AlertDialog.Builder(this)
            .setTitle(UiText.t("Mods de ", "Mods for ") + game(this).title)
            .setSingleChoiceItems(shown.toArray(new String[0]), names.indexOf(current) + 1, (d, i) -> {
                selectMod(i == 0 ? "" : names.get(i - 1)); d.dismiss(); refresh();
            })
            .setPositiveButton(UiText.t("Importar carpeta", "Import folder"), (d, w) -> startActivityForResult(
                new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), 4))
            .setNegativeButton(UiText.t("Cerrar", "Close"), null);
        if (!current.isEmpty()) dialog.setNeutralButton(UiText.t("Borrar ", "Delete ") + current, (d, w) -> deleteMod(current));
        dialog.show();
    }
    private void deleteMod(String name) {
        new AlertDialog.Builder(this).setTitle(UiText.t("¿Borrar ", "Delete ") + name + "?")
            .setMessage(UiText.t("Se borran los archivos del mod. Sus partidas guardadas se quedan, por si lo vuelves a importar.",
                "The mod's files are deleted. Its saved games stay, in case you import it again."))
            .setPositiveButton(UiText.t("Borrar", "Delete"), (d, w) -> {
                String message = null;
                try { erase(new File(mods(this, game(this)), name)); } catch (IOException e) { message = e.getMessage(); }
                selectMod(""); refresh();
                if (message != null) status.setText(message);
            }).setNegativeButton(UiText.t("Cancelar", "Cancel"), null).show();
    }
    private void importMod(Uri tree) {
        Game game = game(this);
        importing = true; refresh(); status.setText(UiText.t("Importando…", "Importing…"));
        new Thread(() -> {
            String message;
            File stage = new File(getExternalFilesDir(null), "mod-pending");
            try {
                erase(stage);
                if (!stage.mkdirs()) throw new IOException(UiText.t("No se pudo crear la carpeta de importación", "Could not create the import folder"));
                List<String[]> found = new ArrayList<>();
                String root = DocumentsContract.getTreeDocumentId(tree);
                findMods(tree, root, shownName(DocumentsContract.buildDocumentUriUsingTree(tree, root)), 2, found);
                if (found.isEmpty()) throw new IOException(UiText.t(
                    "esa carpeta no tiene un mod. Elige la que contiene sus archivos .pk3.",
                    "that folder has no mod. Choose the one that contains its .pk3 files."));
                if (found.size() > 1) throw new IOException(UiText.t(
                    "ahí hay más de un mod. Elige la carpeta de uno solo.", "there is more than one mod there. Choose the folder of just one."));
                String name = Mods.name(found.get(0)[1]);
                boolean program = copyMod(tree, found.get(0)[0], stage);
                File target = new File(mods(this, game), name);
                target.getParentFile().mkdirs();
                erase(target);
                if (!stage.renameTo(target)) throw new IOException(UiText.t("No se pudo guardar el mod", "Could not store the mod"));
                store(this).edit().putString("mod_" + game.id, name).commit();
                message = UiText.t("Mod importado: ", "Mod imported: ") + name + (program ? UiText.t(
                    ". Trae un programa propio (.dll) que aquí no puede usarse: quizá no funcione.",
                    ". It brings its own program (.dll), which cannot be used here: it may not work.") : ".");
            } catch (Exception e) {
                message = UiText.t("No se pudo importar: ", "Import failed: ") + e.getMessage();
                try { erase(stage); } catch (IOException cleanup) { }
            }
            final String resultMessage = message;
            runOnUiThread(() -> { importing = false; refresh(); status.setText(resultMessage); });
        }, "mod-import").start();
    }
    /** {document id, name} of the folders that hold a mod: the picked one or those up to {@code depth} levels below it. */
    private void findMods(Uri tree, String id, String name, int depth, List<String[]> found) throws IOException {
        List<String[]> folders = new ArrayList<>();
        for (String[] child : children(tree, id)) {
            if (Game.binary(child[1]) != null || child[1].matches("(?i)pak(uo0)?0\\.pk3")) throw new IOException(UiText.t(
                "esa es la carpeta del juego. Elige la del mod.", "that is the game's folder. Choose the mod's."));
            if (Mods.content(child[1], child[2] != null)) { found.add(new String[]{id, name}); return; }
            if (child[2] != null) folders.add(child);
        }
        if (depth > 0) for (String[] folder : folders) findMods(tree, folder[0], folder[1], depth - 1, found);
    }
    /** {document id, name, "dir" or null} of everything in a folder. */
    private List<String[]> children(Uri tree, String id) throws IOException {
        List<String[]> all = new ArrayList<>();
        String[] columns = {DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE};
        try (Cursor cursor = getContentResolver().query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, id), columns, null, null, null)) {
            if (cursor == null) throw new IOException(UiText.t("El proveedor no respondió", "The file provider did not respond"));
            while (cursor.moveToNext()) {
                String name = cursor.getString(1);
                if (name == null || name.contains("/") || name.contains("\\") || name.equals("..") || name.equals("."))
                    throw new IOException(UiText.t("Nombre de archivo inválido", "Invalid file name"));
                all.add(new String[]{cursor.getString(0), name,
                    DocumentsContract.Document.MIME_TYPE_DIR.equals(cursor.getString(2)) ? "dir" : null});
            }
        }
        return all;
    }
    /** Copies a mod whole; true if it has a .dll, which was left out. */
    private boolean copyMod(Uri tree, String id, File out) throws IOException {
        boolean program = false;
        for (String[] child : children(tree, id)) {
            File target = new File(out, child[1]);
            if (child[2] != null) {
                if (!target.isDirectory() && !target.mkdirs()) throw new IOException(UiText.t("No se pudo crear ", "Could not create ") + child[1]);
                program |= copyMod(tree, child[0], target);
            } else if (Mods.copied(child[1])) copyFile(tree, child[0], child[1], target);
            else program |= child[1].toLowerCase(Locale.ROOT).endsWith(".dll");
        }
        return program;
    }
    private void copyFile(Uri tree, String id, String name, File target) throws IOException {
        runOnUiThread(() -> status.setText(importing(name)));
        try (InputStream in = getContentResolver().openInputStream(DocumentsContract.buildDocumentUriUsingTree(tree, id));
             OutputStream dest = new FileOutputStream(target)) {
            if (in == null) throw new IOException(UiText.t("No se pudo abrir ", "Could not open ") + name);
            byte[] buffer = new byte[1024 * 1024]; int count;
            while ((count = in.read(buffer)) != -1) dest.write(buffer, 0, count);
        }
    }
    private void open(String url) {
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); }
        catch (android.content.ActivityNotFoundException e) { status.setText(url); }
    }
    /** Somebody changed this APK and signed it with another key: say so on every start, but do not block. */
    private void showAltered() {
        alteredShown = true;
        new AlertDialog.Builder(this).setCancelable(false)
            .setTitle(UiText.t("⚠ Esta copia fue alterada", "⚠ This copy was altered"))
            .setMessage(UiText.t(
                "Esta app no lleva la firma original de CallofRecomp: alguien la modificó y la volvió a publicar. Podría incluir anuncios o código que no es nuestro.\n\nCallofRecomp es gratis. Desinstala esta copia y descarga la original en GitHub:\n",
                "This app does not carry the original CallofRecomp signature: someone modified it and published it again. It may include ads or code that is not ours.\n\nCallofRecomp is free. Uninstall this copy and download the original from GitHub:\n")
                + PROJECT_URL)
            .setPositiveButton(UiText.t("Descargar la original", "Get the original"), (d, w) -> open(PROJECT_URL + "/releases/latest"))
            .setNegativeButton(UiText.t("Continuar", "Continue"), (d, w) -> showWelcome()).show();
    }
    /** Shown until it is accepted once. */
    private void showWelcome() {
        android.content.SharedPreferences seen = getSharedPreferences("launcher", MODE_PRIVATE);
        if (seen.getBoolean("welcome", false)) return;
        new AlertDialog.Builder(this).setCancelable(false)
            .setTitle(UiText.t("CallofRecomp es gratis", "CallofRecomp is free"))
            .setMessage(UiText.t(
                "Solo se distribuye en GitHub:\n" + PROJECT_URL + "\n\nNo respaldamos paquetes que ya traigan los archivos del juego: usa los de tu propia copia.\n\nUna vez al día la app mira en GitHub si hay una versión nueva. Se puede apagar en Ajustes.",
                "It is only distributed on GitHub:\n" + PROJECT_URL + "\n\nWe do not endorse packages that already include the game files: use the ones from your own copy.\n\nOnce a day the app looks on GitHub for a new version. You can turn this off in Settings."))
            .setPositiveButton(UiText.t("Entendido", "Got it"), (d, w) -> seen.edit().putBoolean("welcome", true).apply())
            .setNeutralButton(UiText.t("Ver GitHub", "Open GitHub"), (d, w) -> { seen.edit().putBoolean("welcome", true).apply(); open(PROJECT_URL); })
            .show();
    }
    /** Not before the welcome notice, which explains it, nor in altered copies, which already point to GitHub. */
    private void checkForUpdate() {
        if (!getSharedPreferences("launcher", MODE_PRIVATE).getBoolean("welcome", false)
            || !Updates.due(this) || Authenticity.altered(this)) return;
        new Thread(() -> {
            String latest = Updates.latest();
            if (latest == null) return;  // offline: try again on the next start
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                Updates.checked(this);
                if (Updates.newer(latest, appVersion())) showUpdate(latest);
            });
        }, "update-check").start();
    }
    private void showUpdate(String version) {
        new AlertDialog.Builder(this)
            .setTitle(UiText.t("Hay una versión nueva: ", "New version available: ") + version)
            .setMessage(UiText.t(
                "Tienes la " + appVersion() + ". Descarga la nueva desde GitHub e instálala encima: no pierdes partidas ni ajustes.",
                "You have " + appVersion() + ". Download the new one from GitHub and install it over this one: your saves and settings stay."))
            .setPositiveButton(UiText.t("Descargar", "Download"), (d, w) -> open(Updates.LATEST))
            .setNegativeButton(UiText.t("Ahora no", "Not now"), null)
            .setNeutralButton(UiText.t("No avisar más", "Don't tell me again"), (d, w) -> Updates.setEnabled(this, false))
            .show();
    }
    /** Name that the file provider shows for a document; null if it does not say. */
    private String shownName(Uri document) {
        try (Cursor c = getContentResolver().query(document, new String[]{DocumentsContract.Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
            return c != null && c.moveToFirst() ? c.getString(0) : null;
        } catch (Exception e) { return null; }
    }
    /** Only informs: the import goes on behind it. */
    private void showApkVision() {
        if (isFinishing() || isDestroyed()) return;
        new AlertDialog.Builder(this)
            .setTitle(UiText.t("Estos archivos vienen de APKVision", "These files come from APKVision"))
            .setMessage(UiText.t(
                "CallofRecomp no reparte el juego ni tiene relación con esa página. Usa los archivos de tu propia copia y descarga la app solo desde GitHub:\n",
                "CallofRecomp does not distribute the game and has nothing to do with that site. Use the files from your own copy and download the app only from GitHub:\n")
                + PROJECT_URL)
            .setPositiveButton(UiText.t("Continuar", "Continue"), null)
            .setNeutralButton(UiText.t("Ver GitHub", "Open GitHub"), (d, w) -> open(PROJECT_URL))
            .show();
    }
    @Override protected void onResume() { super.onResume(); if (status != null && !importing) refresh(); }
    private void refresh() {
        Game game = game(this);
        boolean ready = Installation.valid(originals(this), game); play.setEnabled(ready && !importing);
        for (Game g : Game.values()) {
            Button b = games[g.ordinal()];
            Look.option(b, g == game);
            b.setText(g.present(originals(this)) ? "✓  " + g.title : g.title);
        }
        choose.setEnabled(!importing); choosePackage.setEnabled(!importing);
        String mod = mod(this);
        mods.setVisibility(ready ? View.VISIBLE : View.GONE); mods.setEnabled(!importing);
        mods.setText(mod.isEmpty() ? UiText.t("Mods: ninguno", "Mods: none") : "Mod: " + mod);
        status.setText(ready ? UiText.t("Instalación lista. ¡A jugar!", "Installation ready. Let's play!")
            : game == Game.UO ? UiText.t(
                "Importa tu instalación de PC con United Offensive 1.51 (CoDUOSP.exe, sus tres DLL y las carpetas uo y main). Si ya tienes Call of Duty aquí, no se pierde.",
                "Import your PC installation with United Offensive 1.51 (CoDUOSP.exe, its three DLLs and the uo and main folders). Call of Duty stays if you already have it here.")
            : UiText.t("Importa tu instalación de PC (CoDSP.exe, las tres DLL y main con los PK3) o un paquete .codpack.",
                "Import your PC installation (CoDSP.exe, the three DLLs and main with the PK3 files) or a .codpack package."));
        if (statusDot != null) statusDot.setBackground(rounded(ready ? Look.GOOD : Look.WARNING, dp(6), 0));
        play.setAlpha(play.isEnabled() ? 1f : .45f);
        boolean install = !ready || showInstall || importing;
        if (installHeader != null) {
            installHeader.setVisibility(install ? View.VISIBLE : View.GONE);
            installRow.setVisibility(install ? View.VISIBLE : View.GONE);
            changeFiles.setVisibility(install ? View.GONE : View.VISIBLE);
        }
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == 3) {
            if (result != RESULT_OK || data == null || data.getData() == null) return;
            try (OutputStream out = getContentResolver().openOutputStream(data.getData())) {
                if (out == null) throw new IOException("no output");
                out.write(logReport(4 << 20).getBytes(StandardCharsets.UTF_8));
                status.setText(UiText.t("Registro guardado.", "Log saved."));
            } catch (IOException e) {
                status.setText(UiText.t("No se pudo guardar el registro.", "Could not save the log."));
            }
            return;
        }
        if (request == 4 && result == RESULT_OK && data != null && data.getData() != null && !importing) { importMod(data.getData()); return; }
        if ((request != 1 && request != 2) || result != RESULT_OK || data == null || data.getData() == null || importing) return;
        Uri tree = data.getData();
        importing = true; play.setEnabled(false); choose.setEnabled(false); choosePackage.setEnabled(false); status.setText(UiText.t("Importando…", "Importing…"));
        new Thread(() -> {
            String message;
            File stage = new File(getExternalFilesDir(null), "import-pending");
            try {
                String id = request == 1 ? DocumentsContract.getTreeDocumentId(tree) : DocumentsContract.getDocumentId(tree);
                Uri picked = request == 1 ? DocumentsContract.buildDocumentUriUsingTree(tree, id) : tree;
                if (Installation.fromApkVision(id, shownName(picked))) runOnUiThread(this::showApkVision);
            } catch (RuntimeException unknownProvider) { }
            try {
                erase(stage);
                if (!stage.mkdirs()) throw new IOException(UiText.t("No se pudo crear la carpeta de importación", "Could not create the import folder"));
                if (request == 2) {
                    try (InputStream in = getContentResolver().openInputStream(tree)) {
                        if (in == null) throw new IOException(UiText.t("No se pudo abrir el paquete", "Could not open the package"));
                        GamePackage.unpack(in, stage, name -> runOnUiThread(() -> status.setText(importing(name))));
                    }
                } else copyTree(tree, DocumentsContract.getTreeDocumentId(tree), stage, false);
                if (Installation.empty(stage)) throw new IOException(request == 2
                    ? UiText.t("ese paquete no tiene archivos del juego.", "that package has no game files.")
                    : UiText.t("esa carpeta no tiene archivos del juego. Elige la carpeta de instalación, la que contiene main.",
                        "that folder has no game files. Choose the installation folder, the one that contains main."));
                File target = originals(this);
                List<String> kept = Installation.adopt(target, stage);  // the other game, if this import lacks it
                boolean any = false;
                for (Game g : Game.values()) {
                    if (!g.present(stage)) continue;
                    if (!Installation.valid(stage, g)) {
                        Installation.giveBack(target, stage, kept);
                        throw new IOException(UiText.t("Binarios incompatibles de ", "Incompatible binaries of ") + g.title
                            + (g == Game.UO ? " (1.51)" : " (1.5)"));
                    }
                    any = true;
                }
                if (!any) {
                    Installation.giveBack(target, stage, kept);
                    throw new IOException(UiText.t(
                        "Carpeta incompleta: selecciona la carpeta de instalación, la que contiene main",
                        "Incomplete folder: choose the installation folder, the one that contains main"));
                }
                File previous = new File(getExternalFilesDir(null), "originals-previous");
                erase(previous);
                if (target.exists() && !target.renameTo(previous)) {
                    Installation.giveBack(target, stage, kept);
                    throw new IOException(UiText.t("No se pudo conservar la instalación anterior", "Could not keep the previous installation"));
                }
                if (!stage.renameTo(target)) {
                    previous.renameTo(target);
                    Installation.giveBack(target, stage, kept);
                    throw new IOException(UiText.t("No se pudo activar la instalación importada", "Could not activate the imported installation"));
                }
                erase(previous); message = UiText.t("Importación terminada.", "Import finished.");
            } catch (Exception e) {
                message = UiText.t("No se pudo importar: ", "Import failed: ") + e.getMessage();
                try { erase(stage); } catch (IOException cleanup) {
                    message += UiText.t(". No se pudo limpiar la carpeta temporal", ". Could not clean up the temporary folder");
                }
            }
            final String resultMessage = message;
            runOnUiThread(() -> { importing = false; refresh(); status.setText(resultMessage + "\n"); });
        }, "original-import").start();
    }
    private static String importing(String name) {
        return UiText.t("Importando ", "Importing ") + name + "…";
    }
    private void copyTree(Uri tree, String id, File out, boolean main) throws IOException {
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, id);
        String[] columns = {DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE};
        try (Cursor cursor = getContentResolver().query(children, columns, null, null, null)) {
            if (cursor == null) throw new IOException(UiText.t("El proveedor no respondió", "The file provider did not respond"));
            while (cursor.moveToNext()) {
                String child = cursor.getString(0), name = cursor.getString(1), mime = cursor.getString(2);
                String lower = name.toLowerCase(Locale.ROOT);
                if (!main && Game.packFolder(lower) && DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                    File folder = new File(out, lower); folder.mkdirs(); copyTree(tree, child, folder, true);
                } else if (main ? lower.endsWith(".pk3") : Game.binary(lower) != null) {
                    if (name.contains("/") || name.contains("\\") || name.equals(".."))
                        throw new IOException(UiText.t("Nombre de archivo inválido", "Invalid file name"));
                    String canonical = main ? lower : Game.binary(lower);
                    copyFile(tree, child, name, new File(out, canonical));
                }
            }
        }
    }
    private static void erase(File file) throws IOException {
        if (!file.exists()) return;
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children == null) throw new IOException(UiText.t("No se pudo leer ", "Could not read ") + file.getName());
            for (File child : children) erase(child);
        }
        if (!file.delete()) throw new IOException(UiText.t("No se pudo borrar ", "Could not delete ") + file.getName());
    }
    /** Device summary plus the last {@code limit} bytes of the game log, for bug reports. */
    private String logReport(int limit) {
        String version;
        try { version = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
        catch (Exception e) { version = "?"; }
        StringBuilder text = new StringBuilder();
        text.append("CallofRecomp ").append(version).append('\n')
            .append("Device: ").append(Build.MANUFACTURER).append(' ').append(Build.MODEL)
            .append(" (").append(Build.HARDWARE).append(")\n")
            .append("Android ").append(Build.VERSION.RELEASE).append(" (API ").append(Build.VERSION.SDK_INT)
            .append("), ABI ").append(Build.SUPPORTED_ABIS.length > 0 ? Build.SUPPORTED_ABIS[0] : "?").append('\n')
            .append("Game: ").append(game(this).title).append('\n')
            .append("Graphics mode: ").append(performanceMode(this)).append('\n')
            .append("Signature: ").append(Authenticity.altered(this) ? "not official" : "ok").append('\n');
        describe(text);
        String last = tail("codrecomp.log", limit * 3 / 4), previous = tail("codrecomp.prev.log", limit / 4);
        text.append("\n").append(last != null ? last : UiText.t("Todavía no hay registro del juego.", "There is no game log yet."));
        if (previous != null) text.append("\n\n===== Session before that =====\n").append(previous);
        return text.toString();
    }
    /** What a report needs and the game's own log does not say: memory, space, mods and how the last runs ended. */
    private void describe(StringBuilder text) {
        ActivityManager manager = (ActivityManager)getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
        manager.getMemoryInfo(memory);
        Game game = game(this);
        File originals = originals(this);
        String mod = mod(this);
        text.append("Memory: ").append(memory.availMem >> 20).append(" MB free of ").append(memory.totalMem >> 20)
            .append(memory.lowMemory ? " (low)" : "").append("\nStorage: ").append(getFilesDir().getUsableSpace() >> 20).append(" MB free\n")
            .append("Files: ").append(game.present(originals) ? "complete" : "incomplete")
            .append(", language ").append(Installation.language(originals)).append('\n')
            .append("Extra .pk3: ").append(Mods.extraPacks(new File(originals, "main")));
        if (game == Game.UO) text.append(" | uo: ").append(Mods.extraPacks(new File(originals, "uo")));
        text.append("\nMod: ").append(mod.isEmpty() ? "none" : mod + ": " + Mods.extraPacks(new File(mods(this, game), mod))).append('\n');
        if (Build.VERSION.SDK_INT >= 30) endings(text, manager);
    }
    private void endings(StringBuilder text, ActivityManager manager) {
        // Main process only: the shader helpers end whenever they are not needed.
        int shown = 0;
        for (android.app.ApplicationExitInfo exit : manager.getHistoricalProcessExitReasons(getPackageName(), 0, 0)) {
            if (!getPackageName().equals(exit.getProcessName())) continue;
            text.append("Ended ").append(new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT).format(new java.util.Date(exit.getTimestamp())))
                .append(": ").append(ending(exit.getReason())).append(", status ").append(exit.getStatus())
                .append(", ").append(exit.getRss() >> 10).append(" MB");
            if (exit.getDescription() != null && !exit.getDescription().isEmpty()) text.append(", ").append(exit.getDescription());
            text.append('\n');
            if (++shown == 3) break;
        }
    }
    private static String ending(int reason) {
        switch (reason) {
            case android.app.ApplicationExitInfo.REASON_EXIT_SELF: return "closed by itself";
            case android.app.ApplicationExitInfo.REASON_SIGNALED: return "killed by a signal";
            case android.app.ApplicationExitInfo.REASON_LOW_MEMORY: return "the phone ran out of memory";
            case android.app.ApplicationExitInfo.REASON_CRASH: return "crash (Java)";
            case android.app.ApplicationExitInfo.REASON_CRASH_NATIVE: return "crash (game)";
            case android.app.ApplicationExitInfo.REASON_ANR: return "not responding";
            case android.app.ApplicationExitInfo.REASON_USER_REQUESTED: return "closed by the user";
            default: return "reason " + reason;
        }
    }
    /** Last {@code limit} bytes of a log of the selected game, or null. */
    private String tail(String name, int limit) {
        try (RandomAccessFile in = new RandomAccessFile(new File(profile(this), name), "r")) {
            long offset = Math.max(0, in.length() - limit); in.seek(offset);
            byte[] data = new byte[(int)(in.length() - offset)]; in.readFully(data);
            return (offset > 0 ? "[...]\n" : "") + new String(data, StandardCharsets.UTF_8);
        } catch (IOException none) { return null; }
    }
    private void showLog() {
        new AlertDialog.Builder(this).setTitle(UiText.t("Registro", "Log")).setMessage(logReport(40000))
            .setPositiveButton(UiText.t("Cerrar", "Close"), null).show();
    }
}
