package org.callofrecomp;

import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Binder;
import android.os.IBinder;
import java.io.File;

/**
 * Compiles effects in a process of its own while the game is in the menu or loading
 * (runtime/shader_prep.c). The graphics driver compiles one at a time per process, so
 * the first launch needs several of these to be quick. Each subclass is one process.
 */
public class ShaderHelper extends Service {
    public static class One extends ShaderHelper { }
    public static class Two extends ShaderHelper { }
    public static class Three extends ShaderHelper { }
    public static class Four extends ShaderHelper { }
    private static final Class<?>[] ALL = {One.class, Two.class, Three.class, Four.class};

    private static native void compile(String path);

    @Override public IBinder onBind(Intent intent) {
        new Thread(() -> {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_LESS_FAVORABLE);
            try {
                System.loadLibrary("shaders");
                compile(new File(getFilesDir(), "shader_jobs").getPath());
            } catch (UnsatisfiedLinkError error) { android.util.Log.w("CallofRecomp", "No shader helper", error); }
        }, "shaders").start();
        return new Binder();
    }
    /** The game unbinds when nothing is left; the process has no other use. */
    @Override public void onDestroy() { super.onDestroy(); Runtime.getRuntime().halt(0); }

    /** The game's side: the helpers it has running. */
    static final class Group {
        private final Context context;
        private final java.util.ArrayList<ServiceConnection> bound = new java.util.ArrayList<>();
        Group(Context context) { this.context = context.getApplicationContext(); }

        void run(boolean needed) {
            if (needed == !bound.isEmpty()) return;
            if (!needed) { stop(); return; }
            // One core for the game and one for its own compiling thread.
            int count = Math.min(ALL.length, Runtime.getRuntime().availableProcessors() - 2);
            android.app.ActivityManager manager = (android.app.ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
            if (manager.isLowRamDevice()) count = Math.min(count, 1);
            for (int i = 0; i < count; i++) {
                ServiceConnection connection = new ServiceConnection() {
                    @Override public void onServiceConnected(ComponentName name, IBinder service) { }
                    @Override public void onServiceDisconnected(ComponentName name) { }
                };
                bound.add(connection);
                context.bindService(new Intent(context, ALL[i]), connection, Context.BIND_AUTO_CREATE);
            }
        }
        void stop() {
            for (ServiceConnection connection : bound)
                try { context.unbindService(connection); } catch (IllegalArgumentException ignored) { }
            bound.clear();
        }
    }
}
