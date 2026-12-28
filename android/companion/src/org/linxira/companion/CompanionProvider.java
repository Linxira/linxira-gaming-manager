package org.linxira.companion;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.util.Base64;

import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Synchronous fixed-operation bridge for linxira-android.
 *
 * Only the Android shell/root UID (ADB shell) and the companion app itself may
 * call it. Callers pass one URL-safe base64 JSON argument naming an allowed
 * method. The provider never accepts arbitrary shell commands, raw Intents,
 * package class names, file paths, or SQL.
 */
public final class CompanionProvider extends ContentProvider {
    private static final int UID_ROOT = 0;
    private static final int UID_SHELL = 2000;
    private static final Set<String> METHODS = new HashSet<>(Arrays.asList(
            "status", "dump", "current", "tap", "swipe", "click_text", "click_id",
            "global", "notifications"
    ));
    private static final Set<String> GLOBAL_ACTIONS = new HashSet<>(Arrays.asList(
            "BACK", "HOME", "RECENTS", "NOTIFICATIONS", "QUICK_SETTINGS"
    ));

    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs,
                        String sortOrder) {
        throw new UnsupportedOperationException("query is not supported");
    }

    @Override
    public String getType(Uri uri) {
        return "application/json";
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("insert is not supported");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("delete is not supported");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("update is not supported");
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        Bundle output = new Bundle();
        try {
            int caller = Binder.getCallingUid();
            if (caller != UID_ROOT && caller != UID_SHELL && caller != Process.myUid()) {
                throw new SecurityException("Caller is not allowed to use the Linxira companion");
            }
            if (method == null || !METHODS.contains(method)) {
                throw new IllegalArgumentException("Unsupported companion method");
            }
            JSONObject request = new JSONObject();
            if (arg != null && !arg.isEmpty()) {
                byte[] decoded = Base64.decode(arg, Base64.URL_SAFE | Base64.NO_WRAP);
                if (decoded.length > 20000) {
                    throw new IllegalArgumentException("Companion request is too large");
                }
                request = new JSONObject(new String(decoded, StandardCharsets.UTF_8));
            }
            JSONObject payload = request;
            JSONObject data = runOnMain(() -> dispatch(method, payload));
            JSONObject envelope = new JSONObject();
            envelope.put("ok", true);
            envelope.put("data", data);
            output.putString("json", envelope.toString());
        } catch (Throwable error) {
            try {
                JSONObject envelope = new JSONObject();
                envelope.put("ok", false);
                envelope.put("error", message(error));
                output.putString("json", envelope.toString());
            } catch (Exception ignored) {
                output.putString("json", "{\"ok\":false,\"error\":\"Companion failure\"}");
            }
        }
        return output;
    }

    private JSONObject runOnMain(Callable<JSONObject> task) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return task.call();
        }
        CountDownLatch latch = new CountDownLatch(1);
        AtomicReference<JSONObject> result = new AtomicReference<>();
        AtomicReference<Throwable> failure = new AtomicReference<>();
        boolean posted = mainHandler.post(() -> {
            try {
                result.set(task.call());
            } catch (Throwable error) {
                failure.set(error);
            } finally {
                latch.countDown();
            }
        });
        if (!posted) {
            throw new IllegalStateException("Companion main thread is unavailable");
        }
        if (!latch.await(5000, TimeUnit.MILLISECONDS)) {
            throw new IllegalStateException("Companion operation timed out");
        }
        if (failure.get() != null) {
            Throwable error = failure.get();
            throw new IllegalStateException(message(error), error);
        }
        return result.get();
    }

    private JSONObject dispatch(String method, JSONObject payload) throws Exception {
        LinxiraAccessibilityService accessibility = LinxiraAccessibilityService.getInstance();
        LinxiraNotificationListener listener = LinxiraNotificationListener.getInstance();
        switch (method) {
            case "status": {
                JSONObject result = new JSONObject();
                result.put("package", "org.linxira.companion");
                result.put("version", 1);
                result.put("accessibility_connected", accessibility != null);
                result.put("notification_listener_connected", listener != null);
                return result;
            }
            case "notifications": {
                if (listener == null) {
                    throw new IllegalStateException("Notification listener is not connected");
                }
                return listener.snapshot();
            }
            case "dump": {
                requireAccessibility(accessibility);
                return accessibility.dump(intArg(payload, "max_nodes", 500, 1, 2000));
            }
            case "current": {
                requireAccessibility(accessibility);
                return accessibility.currentActivity();
            }
            case "tap": {
                requireAccessibility(accessibility);
                int x = intArg(payload, "x", 0, 0, 100000);
                int y = intArg(payload, "y", 0, 0, 100000);
                boolean done = accessibility.tap(x, y);
                JSONObject result = new JSONObject();
                result.put("result", done);
                result.put("x", x);
                result.put("y", y);
                return result;
            }
            case "swipe": {
                requireAccessibility(accessibility);
                int x1 = intArg(payload, "x1", 0, 0, 100000);
                int y1 = intArg(payload, "y1", 0, 0, 100000);
                int x2 = intArg(payload, "x2", 0, 0, 100000);
                int y2 = intArg(payload, "y2", 0, 0, 100000);
                int duration = intArg(payload, "duration", 300, 1, 60000);
                boolean done = accessibility.swipe(x1, y1, x2, y2, duration);
                JSONObject result = new JSONObject();
                result.put("result", done);
                return result;
            }
            case "click_text": {
                requireAccessibility(accessibility);
                return accessibility.clickText(stringArg(payload, "text", 1, 500));
            }
            case "click_id": {
                requireAccessibility(accessibility);
                String resourceId = stringArg(payload, "resource_id", 1, 200);
                if (!resourceId.matches("[A-Za-z0-9_.:/$-]+")) {
                    throw new IllegalArgumentException("Invalid resource id");
                }
                return accessibility.clickId(resourceId);
            }
            case "global": {
                requireAccessibility(accessibility);
                String action = stringArg(payload, "action", 1, 32);
                if (!GLOBAL_ACTIONS.contains(action)) {
                    throw new IllegalArgumentException("Unsupported global action");
                }
                return accessibility.globalAction(action);
            }
            default:
                throw new IllegalArgumentException("Unsupported companion method");
        }
    }

    private static void requireAccessibility(LinxiraAccessibilityService service) {
        if (service == null) {
            throw new IllegalStateException(
                    "Linxira Companion accessibility service is not connected; enable it first"
            );
        }
    }

    private static int intArg(JSONObject payload, String key, int defaultValue, int minimum,
                              int maximum) {
        Object value = payload.opt(key);
        if (value == null) {
            return defaultValue;
        }
        if (!(value instanceof Number)) {
            throw new IllegalArgumentException("Invalid numeric field: " + key);
        }
        Number number = (Number) value;
        int parsed = number.intValue();
        if (number instanceof Double && ((Double) number).doubleValue() != parsed) {
            throw new IllegalArgumentException("Invalid numeric field: " + key);
        }
        if (parsed < minimum || parsed > maximum) {
            throw new IllegalArgumentException("Numeric field is out of range: " + key);
        }
        return parsed;
    }

    private static String stringArg(JSONObject payload, String key, int minLength, int maxLength) {
        Object value = payload.opt(key);
        if (!(value instanceof String)) {
            throw new IllegalArgumentException("Missing string field: " + key);
        }
        String text = (String) value;
        if (text.length() < minLength || text.length() > maxLength) {
            throw new IllegalArgumentException("String field has an invalid length: " + key);
        }
        for (int index = 0; index < text.length(); index++) {
            if (text.charAt(index) < 32) {
                throw new IllegalArgumentException("String field contains control characters: " + key);
            }
        }
        if (text.trim().isEmpty()) {
            throw new IllegalArgumentException("String field must not be blank: " + key);
        }
        return text;
    }

    private static String message(Throwable error) {
        String message = error.getMessage();
        return message == null || message.isEmpty() ? error.getClass().getSimpleName() : message;
    }
}
