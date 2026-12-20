package com.aera.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.View;

import java.util.ArrayList;
import java.util.List;

/** Simple grouped bar chart: income (accent) next to expenses (primary) for up to 6 months. */
public class ChartView extends View {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint linePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final List<PackData.MonthPoint> points = new ArrayList<PackData.MonthPoint>();
    private int incomeColor;
    private int expenseColor;
    private int textColor;
    private int gridColor;

    public ChartView(Context context) {
        super(context);
        incomeColor = Ui.color(context, R.color.aera_accent);
        expenseColor = Ui.color(context, R.color.aera_primary);
        textColor = Ui.color(context, R.color.aera_muted);
        gridColor = Ui.color(context, R.color.aera_border);
        linePaint.setStrokeWidth(Ui.dp(context, 1));
        linePaint.setColor(gridColor);
        paint.setTextSize(Ui.dp(context, 11));
    }

    public void setPoints(List<PackData.MonthPoint> data) {
        points.clear();
        if (data != null) {
            points.addAll(data);
        }
        invalidate();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        int width = getWidth();
        int height = getHeight();
        if (width <= 0 || height <= 0) {
            return;
        }
        float labelHeight = Ui.dp(getContext(), 20);
        float topPad = Ui.dp(getContext(), 10);
        float chartBottom = height - labelHeight;
        float chartTop = topPad;

        for (int i = 0; i <= 3; i++) {
            float y = chartTop + (chartBottom - chartTop) * i / 3f;
            canvas.drawLine(0, y, width, y, linePaint);
        }
        if (points.isEmpty()) {
            paint.setColor(textColor);
            paint.setTextAlign(Paint.Align.CENTER);
            canvas.drawText("No transactions yet", width / 2f, (chartTop + chartBottom) / 2f, paint);
            return;
        }
        long max = 1;
        for (PackData.MonthPoint point : points) {
            max = Math.max(max, Math.max(point.incomeCents, point.expenseCents));
        }
        float groupWidth = (float) width / points.size();
        float barWidth = Math.min(Ui.dp(getContext(), 14), groupWidth * 0.26f);
        float gap = Ui.dp(getContext(), 3);
        RectF rect = new RectF();
        paint.setTextAlign(Paint.Align.CENTER);
        for (int i = 0; i < points.size(); i++) {
            PackData.MonthPoint point = points.get(i);
            float center = groupWidth * i + groupWidth / 2f;
            drawBar(canvas, rect, center - gap / 2f - barWidth, chartBottom, barWidth, chartTop,
                    chartBottom, point.incomeCents, max, incomeColor);
            drawBar(canvas, rect, center + gap / 2f, chartBottom, barWidth, chartTop,
                    chartBottom, point.expenseCents, max, expenseColor);
            paint.setColor(textColor);
            canvas.drawText(point.label, center, height - Ui.dp(getContext(), 3), paint);
        }
    }

    private void drawBar(Canvas canvas, RectF rect, float left, float bottom, float barWidth,
                         float chartTop, float chartBottom, long value, long max, int color) {
        if (value <= 0) {
            return;
        }
        float available = chartBottom - chartTop;
        float barHeight = Math.max(Ui.dp(getContext(), 2), available * ((float) value / (float) max));
        rect.set(left, bottom - barHeight, left + barWidth, bottom);
        paint.setColor(color);
        canvas.drawRoundRect(rect, Ui.dp(getContext(), 3), Ui.dp(getContext(), 3), paint);
    }
}
