package com.aera.mobile;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Small helpers that keep the Aera design tokens and spacing in one place. */
public final class Ui {
    private Ui() {
    }

    public static int dp(Context context, float value) {
        return (int) (value * context.getResources().getDisplayMetrics().density + 0.5f);
    }

    public static int color(Context context, int colorRes) {
        return context.getResources().getColor(colorRes, context.getTheme());
    }

    public static GradientDrawable round(Context context, int fillColor, float radiusDp) {
        GradientDrawable shape = new GradientDrawable();
        shape.setShape(GradientDrawable.RECTANGLE);
        shape.setColor(fillColor);
        shape.setCornerRadius(dp(context, radiusDp));
        return shape;
    }

    public static GradientDrawable roundStroke(Context context, int fillColor, float radiusDp,
                                               int strokeColor, float strokeDp) {
        GradientDrawable shape = round(context, fillColor, radiusDp);
        shape.setStroke(dp(context, strokeDp), strokeColor);
        return shape;
    }

    public static GradientDrawable oval(Context context, int fillColor) {
        GradientDrawable shape = new GradientDrawable();
        shape.setShape(GradientDrawable.OVAL);
        shape.setColor(fillColor);
        return shape;
    }

    public static Drawable ripple(Drawable content, int rippleColor) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content, null);
    }

    public static Drawable rippleBg(Context context, Drawable content) {
        int base = color(context, R.color.aera_primary);
        int rippleColor = (base & 0x00FFFFFF) | 0x33000000;
        return ripple(content, rippleColor);
    }

    public static TextView text(Context context, String value, float sp, int colorRes, boolean strong) {
        TextView view = new TextView(context);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        view.setTextColor(color(context, colorRes));
        view.setTypeface(strong ? Typeface.create("sans-serif-medium", Typeface.NORMAL)
                : Typeface.create("sans-serif", Typeface.NORMAL));
        view.setLineSpacing(0f, 1.12f);
        return view;
    }

    public static TextView money(Context context, String value, float sp, int colorRes) {
        TextView view = text(context, value, sp, colorRes, true);
        view.setFontFeatureSettings("tnum");
        return view;
    }

    /** Clickable pill button. Filled uses primary (or accent) fill; outline uses a 1dp border. */
    public static TextView button(Context context, String label, int fillColorRes, int textColorRes,
                                  boolean outline) {
        TextView view = text(context, label, 15f, textColorRes, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(context, 48));
        view.setPadding(dp(context, 18), dp(context, 12), dp(context, 18), dp(context, 12));
        view.setClickable(true);
        view.setFocusable(true);
        GradientDrawable shape;
        if (outline) {
            shape = roundStroke(context, color(context, R.color.aera_surface), 10f,
                    color(context, fillColorRes), 1.25f);
            view.setTextColor(color(context, fillColorRes));
        } else {
            shape = round(context, color(context, fillColorRes), 10f);
        }
        view.setBackground(rippleBg(context, shape));
        return view;
    }

    public static ImageView icon(Context context, int drawableRes, int colorRes, int sizeDp) {
        ImageView image = new ImageView(context);
        image.setImageResource(drawableRes);
        image.setColorFilter(color(context, colorRes));
        image.setLayoutParams(new LinearLayout.LayoutParams(dp(context, sizeDp), dp(context, sizeDp)));
        return image;
    }

    /** Surface card with a subtle border, 12dp radius, 16dp padding and 12dp bottom margin. */
    public static LinearLayout card(Context context) {
        LinearLayout box = new LinearLayout(context);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(context, 16), dp(context, 14), dp(context, 16), dp(context, 14));
        box.setBackground(roundStroke(context, color(context, R.color.aera_surface), 12f,
                color(context, R.color.aera_border), 1f));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, 0, 0, dp(context, 12));
        box.setLayoutParams(params);
        return box;
    }

    public static TextView sectionTitle(Context context, String label) {
        TextView view = text(context, label, 16f, R.color.aera_text, true);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, dp(context, 8), 0, dp(context, 8));
        view.setLayoutParams(params);
        return view;
    }

    public static LinearLayout.LayoutParams rowParams(Context context, int topDp, int bottomDp) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, dp(context, topDp), 0, dp(context, bottomDp));
        return params;
    }

    public static LinearLayout emptyState(Context context, int iconRes, String title, String body) {
        LinearLayout box = new LinearLayout(context);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(dp(context, 24), dp(context, 40), dp(context, 24), dp(context, 40));
        ImageView image = icon(context, iconRes, R.color.aera_muted, 48);
        LinearLayout.LayoutParams imageParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        imageParams.gravity = Gravity.CENTER_HORIZONTAL;
        imageParams.bottomMargin = dp(context, 12);
        box.addView(image, imageParams);
        TextView heading = text(context, title, 18f, R.color.aera_text, true);
        heading.setGravity(Gravity.CENTER);
        box.addView(heading);
        TextView detail = text(context, body, 14f, R.color.aera_muted, false);
        detail.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams detailParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        detailParams.topMargin = dp(context, 6);
        box.addView(detail, detailParams);
        return box;
    }

    public static TextView pill(Context context, String label, int bgRes, int textRes) {
        TextView view = text(context, label, 11f, textRes, true);
        view.setPadding(dp(context, 10), dp(context, 4), dp(context, 10), dp(context, 4));
        view.setBackground(round(context, color(context, bgRes), 20f));
        return view;
    }
}
