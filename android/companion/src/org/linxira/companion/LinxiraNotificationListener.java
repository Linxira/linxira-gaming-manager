package org.linxira.companion;

import android.app.Notification;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Read-only notification companion. It exposes active notifications to the
 * shell/root caller through {@link CompanionProvider}; it never dismisses or
 * modifies notifications.
 */
public final class LinxiraNotificationListener extends NotificationListenerService {
    private static final int MAX_NOTIFICATIONS = 100;
    private static final int MAX_TEXT = 4000;
    private static volatile LinxiraNotificationListener instance;

    static LinxiraNotificationListener getInstance() {
        return instance;
    }

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        instance = this;
    }

    @Override
    public void onListenerDisconnected() {
        if (instance == this) {
            instance = null;
        }
        super.onListenerDisconnected();
    }

    @Override
    public void onDestroy() {
        if (instance == this) {
            instance = null;
        }
        super.onDestroy();
    }

    JSONObject snapshot() throws JSONException {
        StatusBarNotification[] active = getActiveNotifications();
        List<StatusBarNotification> sorted = new ArrayList<>();
        if (active != null) {
            for (StatusBarNotification item : active) {
                if (item != null && item.getNotification() != null) {
                    sorted.add(item);
                }
            }
        }
        Collections.sort(sorted, (left, right) -> Long.compare(right.getPostTime(), left.getPostTime()));
        JSONArray rows = new JSONArray();
        int limit = Math.min(sorted.size(), MAX_NOTIFICATIONS);
        for (int index = 0; index < limit; index++) {
            StatusBarNotification item = sorted.get(index);
            Notification notification = item.getNotification();
            Bundle extras = notification.extras;
            JSONObject row = new JSONObject();
            row.put("key", item.getKey());
            row.put("package", item.getPackageName());
            row.put("post_time", item.getPostTime());
            row.put("ongoing", (notification.flags & Notification.FLAG_ONGOING_EVENT) != 0);
            row.put("clearable", item.isClearable());
            row.put("category", notification.category != null ? notification.category : JSONObject.NULL);
            row.put("title", clean(extras != null ? extras.getCharSequence(Notification.EXTRA_TITLE) : null));
            row.put("text", clean(extras != null ? extras.getCharSequence(Notification.EXTRA_TEXT) : null));
            row.put("big_text", clean(extras != null ? extras.getCharSequence(Notification.EXTRA_BIG_TEXT) : null));
            row.put("sub_text", clean(extras != null ? extras.getCharSequence(Notification.EXTRA_SUB_TEXT) : null));
            rows.put(row);
        }
        JSONObject result = new JSONObject();
        result.put("listener_connected", true);
        result.put("notifications", rows);
        result.put("count", rows.length());
        result.put("truncated", sorted.size() > limit);
        return result;
    }

    private static String clean(CharSequence value) {
        if (value == null) {
            return "";
        }
        String text = value.toString();
        return text.length() > MAX_TEXT ? text.substring(0, MAX_TEXT) : text;
    }
}
