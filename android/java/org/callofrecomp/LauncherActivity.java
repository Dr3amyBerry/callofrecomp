package org.callofrecomp;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.widget.CheckBox;
import android.provider.DocumentsContract;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Spinner;
import android.widget.ArrayAdapter;
import android.widget.AdapterView;
import android.view.View;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

public final class LauncherActivity extends Activity {
    private TextView status;
    /** Voluntary donation page; nothing in the app is unlocked by it. */
    static final String DONATE_URL = "https://ko-fi.com/yosoydreamy";
    private Button play, choose, choosePackage;
    private boolean importing;
    public static File originals(Context c) { return new File(c.getExternalFilesDir(null), "originals"); }
    public static File profile(Context c) { return new File(c.getFilesDir(), "profile"); }
    static int performanceMode(Context context) {
        ActivityManager manager = (ActivityManager)context.getSystemService(Context.ACTIVITY_SERVICE);
        int fallback = manager != null && manager.isLowRamDevice() ? 1 : 0;
        int mode = context.getSharedPreferences("graphics", MODE_PRIVATE).getInt("mode", fallback);
        return mode >= 0 && mode <= 2 ? mode : fallback;
    }
    private static boolean valid(File dir) {
        return Installation.valid(dir);
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL); layout.setPadding(32, 32, 32, 32);
        TextView title = new TextView(this); title.setText("CALLOFRECOMP"); title.setTextSize(30); layout.addView(title);
        TextView description = new TextView(this);
        description.setText("Call of Duty 1.5\n\n" + UiText.t(
            "Importa tu instalación de PC. La carpeta debe contener CoDSP.exe, las tres DLL y main con los archivos PK3. Las partidas se guardan por separado.\n",
            "Import your PC installation. The folder must contain CoDSP.exe, the three DLLs and main with the PK3 files. Saves are kept separately.\n"));
        layout.addView(description);
        status = new TextView(this); layout.addView(status);
        choose = new Button(this); choose.setText(UiText.t("Elegir carpeta del juego", "Choose game folder")); layout.addView(choose);
        choose.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION), 1));
        choosePackage = new Button(this); choosePackage.setText(UiText.t("Importar paquete .codpack", "Import .codpack package")); layout.addView(choosePackage);
        choosePackage.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), 2));
        TextView graphicsLabel = new TextView(this);
        graphicsLabel.setText(UiText.t(
            "Calidad gráfica · Ligero prioriza fluidez; Alta usa resolución nativa.\nSe aplica al iniciar el juego.",
            "Graphics quality · Light favors smoothness; High uses native resolution.\nApplied when the game starts."));
        layout.addView(graphicsLabel);
        Spinner graphics = new Spinner(this);
        // Order is the stored mode index: 0 balanced, 1 light, 2 high.
        graphics.setAdapter(new ArrayAdapter<String>(this, android.R.layout.simple_spinner_dropdown_item,
            new String[]{UiText.t("Equilibrado", "Balanced"), UiText.t("Ligero", "Light"), UiText.t("Alta", "High")}));
        graphics.setSelection(performanceMode(this));
        graphics.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                getSharedPreferences("graphics", MODE_PRIVATE).edit().putInt("mode", position).apply();
            }
            @Override public void onNothingSelected(AdapterView<?> parent) { }
        });
        layout.addView(graphics);
        play = new Button(this); play.setText(UiText.t("Jugar", "Play")); layout.addView(play);
        play.setOnClickListener(v -> { if (!importing && valid(originals(this))) startActivity(new Intent(this, GameActivity.class)); });
        Button log = new Button(this); log.setText(UiText.t("Ver registro", "View log")); layout.addView(log);
        log.setOnClickListener(v -> showLog());
        Button saveLog = new Button(this); saveLog.setText(UiText.t("Guardar registro", "Save log")); layout.addView(saveLog);
        saveLog.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("text/plain")
            .putExtra(Intent.EXTRA_TITLE, "callofrecomp-log.txt"), 3));
        Button shareLog = new Button(this); shareLog.setText(UiText.t("Compartir registro", "Share log")); layout.addView(shareLog);
        shareLog.setOnClickListener(v -> startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND)
            .setType("text/plain").putExtra(Intent.EXTRA_SUBJECT, "CallofRecomp log")
            .putExtra(Intent.EXTRA_TEXT, logReport(60000)), UiText.t("Compartir registro", "Share log"))));
        Button donate = new Button(this); donate.setText(UiText.t("Apoyar en Ko-fi", "Support on Ko-fi")); layout.addView(donate);
        donate.setOnClickListener(v -> {
            try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(DONATE_URL))); }
            catch (android.content.ActivityNotFoundException e) { status.setText(DONATE_URL); }
        });
        // Below Play on purpose: the A/B runner taps Play at a fixed position.
        CheckBox fps = new CheckBox(this);
        fps.setText(UiText.t("Mostrar FPS durante el juego", "Show FPS while playing"));
        fps.setChecked(showFps(this));
        fps.setOnCheckedChangeListener((box, on) ->
            getSharedPreferences("display", MODE_PRIVATE).edit().putBoolean("fps", on).apply());
        layout.addView(fps);
        setContentView(layout); refresh();
    }
    @Override protected void onResume() { super.onResume(); if (status != null && !importing) refresh(); }
    private void refresh() {
        boolean ready = valid(originals(this)); play.setEnabled(ready && !importing);
        choose.setEnabled(!importing); choosePackage.setEnabled(!importing);
        status.setText(ready ? UiText.t("Instalación lista.\n", "Installation ready.\n")
            : UiText.t("Faltan archivos o la instalación no coincide con la versión 1.5 compatible.\n",
                "Files are missing or the installation does not match the compatible 1.5 version.\n"));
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
        if ((request != 1 && request != 2) || result != RESULT_OK || data == null || data.getData() == null || importing) return;
        Uri tree = data.getData();
        importing = true; play.setEnabled(false); choose.setEnabled(false); choosePackage.setEnabled(false); status.setText(UiText.t("Importando…", "Importing…"));
        new Thread(() -> {
            String message;
            File stage = new File(getExternalFilesDir(null), "import-pending");
            try {
                erase(stage);
                if (!stage.mkdirs()) throw new IOException(UiText.t("No se pudo crear la carpeta de importación", "Could not create the import folder"));
                if (request == 2) {
                    try (InputStream in = getContentResolver().openInputStream(tree)) {
                        if (in == null) throw new IOException(UiText.t("No se pudo abrir el paquete", "Could not open the package"));
                        GamePackage.unpack(in, stage, name -> runOnUiThread(() -> status.setText(importing(name))));
                    }
                } else copyTree(tree, DocumentsContract.getTreeDocumentId(tree), stage, false);
                if (!valid(stage)) throw new IOException(UiText.t(
                    "Carpeta incompleta o binarios incompatibles: selecciona la instalación 1.5 compatible",
                    "Incomplete folder or incompatible binaries: choose the compatible 1.5 installation"));
                File previous = new File(getExternalFilesDir(null), "originals-previous");
                erase(previous);
                File target = originals(this);
                if (target.exists() && !target.renameTo(previous))
                    throw new IOException(UiText.t("No se pudo conservar la instalación anterior", "Could not keep the previous installation"));
                if (!stage.renameTo(target)) {
                    previous.renameTo(target);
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
                if (!main && lower.equals("main") && DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                    File folder = new File(out, "main"); folder.mkdirs(); copyTree(tree, child, folder, true);
                } else if (main ? lower.endsWith(".pk3") : lower.equals("codsp.exe") || lower.equals("gamex86.dll")
                        || lower.equals("cgamex86.dll") || lower.equals("uix86.dll")) {
                    if (name.contains("/") || name.contains("\\") || name.equals(".."))
                        throw new IOException(UiText.t("Nombre de archivo inválido", "Invalid file name"));
                    String canonical = lower.equals("codsp.exe") ? "CoDSP.exe" : lower;
                    runOnUiThread(() -> status.setText(importing(name)));
                    try (InputStream in = getContentResolver().openInputStream(DocumentsContract.buildDocumentUriUsingTree(tree, child));
                         OutputStream dest = new FileOutputStream(new File(out, canonical))) {
                        if (in == null) throw new IOException(UiText.t("No se pudo abrir ", "Could not open ") + name);
                        byte[] buffer = new byte[1024 * 1024]; int count;
                        while ((count = in.read(buffer)) != -1) dest.write(buffer, 0, count);
                    }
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
    static boolean showFps(Context context) {
        return context.getSharedPreferences("display", MODE_PRIVATE).getBoolean("fps", false);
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
            .append("Graphics mode: ").append(performanceMode(this)).append("\n\n");
        File log = new File(profile(this), "codrecomp.log");
        try (RandomAccessFile in = new RandomAccessFile(log, "r")) {
            long offset = Math.max(0, in.length() - limit); in.seek(offset);
            byte[] data = new byte[(int)(in.length() - offset)]; in.readFully(data);
            if (offset > 0) text.append("[...]\n");
            text.append(new String(data, StandardCharsets.UTF_8));
        } catch (IOException e) { text.append(UiText.t("Todavía no hay registro del juego.", "There is no game log yet.")); }
        return text.toString();
    }
    private void showLog() {
        String text;
        File log = new File(profile(this), "codrecomp.log");
        try (RandomAccessFile in = new RandomAccessFile(log, "r")) {
            long offset = Math.max(0, in.length() - 32000); in.seek(offset);
            byte[] data = new byte[(int)(in.length() - offset)]; in.readFully(data); text = new String(data, StandardCharsets.UTF_8);
        } catch (IOException e) { text = UiText.t("Todavía no hay registro del juego.", "There is no game log yet."); }
        new AlertDialog.Builder(this).setTitle(UiText.t("Registro", "Log")).setMessage(text)
            .setPositiveButton(UiText.t("Cerrar", "Close"), null).show();
    }
}
