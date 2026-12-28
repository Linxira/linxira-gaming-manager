package org.linxira.companion;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.graphics.Path;
import android.graphics.Rect;
import android.os.Build;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.Deque;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Fixed-operation accessibility companion for Linxira OS.
 *
 * The service never evaluates caller-supplied code or arbitrary Intents. It only
 * traverses the visible window tree and performs the small fixed set of actions
 * exposed by {@link CompanionProvider}.
 */
public final class LinxiraAccessibilityService extends AccessibilityService {
    private static final int MAX_TREE_NODES = 2000;
    private static final int MAX_DEPTH = 60;
    private static volatile LinxiraAccessibilityService instance;

    private volatile String lastPackage;
    private volatile String lastActivity;

    static LinxiraAccessibilityService getInstance() {
        return instance;
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
    }

    @Override
    public void onDestroy() {
        if (instance == this) {
            instance = null;
        }
        super.onDestroy();
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        if (instance == this) {
            instance = null;
        }
        return super.onUnbind(intent);
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null || event.getEventType() != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            return;
        }
        CharSequence packageName = event.getPackageName();
        CharSequence className = event.getClassName();
        if (packageName != null && packageName.length() > 0) {
            lastPackage = packageName.toString();
        }
        if (className != null && className.length() > 0) {
            lastActivity = className.toString();
        }
    }

    @Override
    public void onInterrupt() {
        // No continuous gesture or spoken feedback is performed by this service.
    }

    JSONObject dump(int maxNodes) throws JSONException {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        JSONArray nodes = new JSONArray();
        boolean truncated = false;
        if (root != null) {
            Deque<NodeFrame> stack = new ArrayDeque<>();
            stack.push(new NodeFrame(root, 0));
            int scanned = 0;
            while (!stack.isEmpty()) {
                NodeFrame frame = stack.pop();
                AccessibilityNodeInfo node = frame.node;
                if (node == null) {
                    continue;
                }
                scanned++;
                if (scanned > MAX_TREE_NODES) {
                    truncated = true;
                    break;
                }
                JSONObject rendered = renderNode(node, frame.depth);
                if (rendered != null) {
                    if (nodes.length() >= maxNodes) {
                        truncated = true;
                        break;
                    }
                    nodes.put(rendered);
                }
                if (frame.depth >= MAX_DEPTH) {
                    truncated = true;
                    continue;
                }
                int childCount = node.getChildCount();
                for (int index = childCount - 1; index >= 0; index--) {
                    AccessibilityNodeInfo child = node.getChild(index);
                    if (child != null) {
                        stack.push(new NodeFrame(child, frame.depth + 1));
                    }
                }
            }
        }
        JSONObject result = new JSONObject();
        result.put("nodes", nodes);
        result.put("count", nodes.length());
        result.put("truncated", truncated);
        result.put("package", lastPackage != null ? lastPackage : JSONObject.NULL);
        result.put("activity", lastActivity != null ? lastActivity : JSONObject.NULL);
        return result;
    }

    JSONObject currentActivity() throws JSONException {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        String packageName = lastPackage;
        if (root != null && root.getPackageName() != null) {
            CharSequence value = root.getPackageName();
            if (value.length() > 0) {
                packageName = value.toString();
            }
        }
        String component = null;
        if (packageName != null && lastActivity != null) {
            if (lastActivity.startsWith(".")) {
                component = packageName + "/" + lastActivity;
            } else if (lastActivity.startsWith(packageName + ".")) {
                component = packageName + "/" + lastActivity;
            } else {
                component = packageName + "/" + lastActivity;
            }
        }
        JSONObject result = new JSONObject();
        result.put("package", packageName != null ? packageName : JSONObject.NULL);
        result.put("activity", lastActivity != null ? lastActivity : JSONObject.NULL);
        result.put("component", component != null ? component : JSONObject.NULL);
        return result;
    }

    JSONObject clickText(String text) throws JSONException {
        AccessibilityNodeInfo node = findNode(null, text, false);
        if (node == null) {
            throw new IllegalStateException("No visible node matches that text");
        }
        return clickNode(node, "text", text);
    }

    JSONObject clickId(String resourceId) throws JSONException {
        AccessibilityNodeInfo node = findNode(resourceId, null, true);
        if (node == null) {
            throw new IllegalStateException("No visible node matches that resource id");
        }
        return clickNode(node, "resource_id", resourceId);
    }

    JSONObject globalAction(String action) throws JSONException {
        int code;
        switch (action) {
            case "BACK":
                code = GLOBAL_ACTION_BACK;
                break;
            case "HOME":
                code = GLOBAL_ACTION_HOME;
                break;
            case "RECENTS":
                code = GLOBAL_ACTION_RECENTS;
                break;
            case "NOTIFICATIONS":
                code = GLOBAL_ACTION_NOTIFICATIONS;
                break;
            case "QUICK_SETTINGS":
                code = GLOBAL_ACTION_QUICK_SETTINGS;
                break;
            default:
                throw new IllegalArgumentException("Unsupported global action");
        }
        boolean performed = performGlobalAction(code);
        JSONObject result = new JSONObject();
        result.put("action", action);
        result.put("result", performed);
        return result;
    }

    boolean tap(int x, int y) {
        Path path = new Path();
        path.moveTo(x, y);
        GestureDescription.Builder builder = new GestureDescription.Builder();
        builder.addStroke(new GestureDescription.StrokeDescription(path, 0, 60));
        return dispatchAndWait(builder.build());
    }

    boolean swipe(int x1, int y1, int x2, int y2, int durationMs) {
        Path path = new Path();
        path.moveTo(x1, y1);
        path.lineTo(x2, y2);
        GestureDescription.Builder builder = new GestureDescription.Builder();
        builder.addStroke(new GestureDescription.StrokeDescription(path, 0, durationMs));
        return dispatchAndWait(builder.build());
    }

    private boolean dispatchAndWait(GestureDescription gesture) {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean completed = new AtomicBoolean(false);
        GestureResultCallback callback = new GestureResultCallback() {
            @Override
            public void onCompleted(GestureDescription description) {
                completed.set(true);
                latch.countDown();
            }

            @Override
            public void onCancelled(GestureDescription description) {
                completed.set(false);
                latch.countDown();
            }
        };
        if (!dispatchGesture(gesture, callback, null)) {
            return false;
        }
        try {
            if (!latch.await(2000, TimeUnit.MILLISECONDS)) {
                return false;
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            return false;
        }
        return completed.get();
    }

    private JSONObject clickNode(AccessibilityNodeInfo node, String matchField, String matchValue)
            throws JSONException {
        AccessibilityNodeInfo clickable = node;
        for (int level = 0; level < 8 && clickable != null && !clickable.isClickable(); level++) {
            clickable = clickable.getParent();
        }
        boolean clicked = clickable != null && clickable.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        String method = "action";
        if (!clicked) {
            Rect bounds = new Rect();
            node.getBoundsInScreen(bounds);
            if (bounds.isEmpty()) {
                throw new IllegalStateException("Matched node is not clickable and has empty bounds");
            }
            clicked = tap(bounds.centerX(), bounds.centerY());
            method = "gesture";
        }
        if (!clicked) {
            throw new IllegalStateException("Android rejected the click action");
        }
        JSONObject result = new JSONObject();
        result.put("clicked", true);
        result.put("method", method);
        result.put("matched_on", matchField);
        result.put("match", matchValue);
        result.put("package", textOf(node.getPackageName()));
        result.put("text", textOf(node.getText()));
        result.put("resource_id", textOf(node.getViewIdResourceName()));
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        result.put("bounds", boundsString(bounds));
        return result;
    }

    private AccessibilityNodeInfo findNode(String resourceId, String text, boolean byId) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) {
            return null;
        }
        Deque<AccessibilityNodeInfo> stack = new ArrayDeque<>();
        stack.push(root);
        int scanned = 0;
        while (!stack.isEmpty()) {
            AccessibilityNodeInfo node = stack.pop();
            if (node == null) {
                continue;
            }
            scanned++;
            if (scanned > MAX_TREE_NODES) {
                break;
            }
            if (byId) {
                String viewId = node.getViewIdResourceName();
                if (viewId != null && viewId.equals(resourceId)) {
                    return node;
                }
            } else {
                String label = textOf(node.getText());
                String description = textOf(node.getContentDescription());
                if (text.equals(label) || text.equals(description)) {
                    return node;
                }
            }
            int childCount = node.getChildCount();
            for (int index = childCount - 1; index >= 0; index--) {
                AccessibilityNodeInfo child = node.getChild(index);
                if (child != null) {
                    stack.push(child);
                }
            }
        }
        return null;
    }

    private JSONObject renderNode(AccessibilityNodeInfo node, int depth) throws JSONException {
        String text = textOf(node.getText());
        String description = textOf(node.getContentDescription());
        String resourceId = textOf(node.getViewIdResourceName());
        boolean clickable = node.isClickable();
        boolean longClickable = node.isLongClickable();
        boolean scrollable = node.isScrollable();
        if (text.isEmpty() && description.isEmpty() && resourceId.isEmpty()
                && !clickable && !longClickable && !scrollable) {
            return null;
        }
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        JSONObject item = new JSONObject();
        item.put("class", textOf(node.getClassName()));
        item.put("package", textOf(node.getPackageName()));
        item.put("text", text);
        item.put("content_desc", description);
        item.put("resource_id", resourceId);
        item.put("clickable", clickable);
        item.put("long_clickable", longClickable);
        item.put("enabled", node.isEnabled());
        item.put("checked", node.isChecked());
        item.put("selected", node.isSelected());
        item.put("focusable", node.isFocusable());
        item.put("scrollable", scrollable);
        item.put("bounds", boundsString(bounds));
        JSONArray center = new JSONArray();
        if (!bounds.isEmpty()) {
            center.put(bounds.centerX());
            center.put(bounds.centerY());
            item.put("center", center);
        } else {
            item.put("center", JSONObject.NULL);
        }
        item.put("depth", depth);
        return item;
    }

    private static String boundsString(Rect bounds) {
        return "[" + bounds.left + "," + bounds.top + "][" + bounds.right + "," + bounds.bottom + "]";
    }

    private static String textOf(CharSequence value) {
        return value == null ? "" : value.toString();
    }

    private static final class NodeFrame {
        final AccessibilityNodeInfo node;
        final int depth;

        NodeFrame(AccessibilityNodeInfo node, int depth) {
            this.node = node;
            this.depth = depth;
        }
    }
}
