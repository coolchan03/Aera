package com.aera.mobile;

import android.app.AlertDialog;
import android.app.DatePickerDialog;
import android.app.Dialog;
import android.content.DialogInterface;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.DatePicker;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;
import java.util.UUID;

/** Full-screen transaction editor with date picker, split rows and a live balance check. */
public final class TransactionEditor {
    private TransactionEditor() {
    }

    private static class SplitRow {
        LinearLayout container;
        TextView header;
        Spinner account;
        EditText amount;
        EditText memo;
    }

    public static void show(final MainActivity activity, final PackData pack, final String editId,
                            final Runnable onChanged) {
        if (pack == null || !pack.isOpen()) {
            Toast.makeText(activity, "Open a sync file first.", Toast.LENGTH_LONG).show();
            return;
        }
        final JSONObject existing = editId == null ? null : pack.transactionJson(editId);
        final boolean isNew = existing == null;

        final Dialog dialog = new Dialog(activity);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout root = new LinearLayout(activity);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Ui.color(activity, R.color.aera_bg));
        root.setFitsSystemWindows(true);

        // Header
        LinearLayout header = new LinearLayout(activity);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setBackgroundColor(Ui.color(activity, R.color.aera_surface));
        header.setPadding(Ui.dp(activity, 16), Ui.dp(activity, 12), Ui.dp(activity, 8), Ui.dp(activity, 12));
        TextView title = Ui.text(activity, isNew ? "New transaction" : "Edit transaction", 20f,
                R.color.aera_text, true);
        header.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView close = Ui.text(activity, "Close", 14f, R.color.aera_primary, true);
        close.setGravity(Gravity.CENTER);
        close.setMinHeight(Ui.dp(activity, 48));
        close.setPadding(Ui.dp(activity, 12), 0, Ui.dp(activity, 12), 0);
        close.setClickable(true);
        close.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                dialog.dismiss();
            }
        });
        header.addView(close);
        root.addView(header);
        root.addView(divider(activity));

        // Scrollable form
        ScrollView scroll = new ScrollView(activity);
        scroll.setFillViewport(true);
        LinearLayout form = new LinearLayout(activity);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(Ui.dp(activity, 16), Ui.dp(activity, 8), Ui.dp(activity, 16), Ui.dp(activity, 24));

        form.addView(label(activity, "Date"));
        final EditText dateField = input(activity, "YYYY-MM-DD",
                existing != null ? existing.optString("date", PackData.today()) : PackData.today(),
                InputType.TYPE_CLASS_TEXT);
        dateField.setFocusable(false);
        dateField.setClickable(true);
        dateField.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                openDatePicker(activity, dateField);
            }
        });
        form.addView(dateField);

        form.addView(label(activity, "Description"));
        final EditText descriptionField = input(activity, "What was this for?",
                existing != null ? existing.optString("description", "") : "", InputType.TYPE_CLASS_TEXT);
        form.addView(descriptionField);

        form.addView(label(activity, "Reference number (optional)"));
        final EditText numberField = input(activity, "Check number or reference",
                existing != null ? existing.optString("number", "") : "", InputType.TYPE_CLASS_TEXT);
        form.addView(numberField);

        // Splits header
        LinearLayout splitHeader = new LinearLayout(activity);
        splitHeader.setOrientation(LinearLayout.HORIZONTAL);
        splitHeader.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams splitHeaderParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        splitHeaderParams.topMargin = Ui.dp(activity, 16);
        splitHeaderParams.bottomMargin = Ui.dp(activity, 4);
        TextView splitsTitle = Ui.text(activity, "Splits", 16f, R.color.aera_text, true);
        splitHeader.addView(splitsTitle, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        final TextView addSplit = Ui.button(activity, "+ Add split", R.color.aera_primary,
                R.color.aera_primary, true);
        addSplit.setTextSize(13f);
        addSplit.setMinHeight(Ui.dp(activity, 40));
        addSplit.setPadding(Ui.dp(activity, 12), Ui.dp(activity, 6), Ui.dp(activity, 12), Ui.dp(activity, 6));
        splitHeader.addView(addSplit);
        form.addView(splitHeader, splitHeaderParams);

        TextView hint = Ui.text(activity, "Debit is positive, credit is negative. "
                + "At least two splits must add up to 0.00.", 12f, R.color.aera_muted, false);
        form.addView(hint);

        final LinearLayout splitsBox = new LinearLayout(activity);
        splitsBox.setOrientation(LinearLayout.VERTICAL);
        form.addView(splitsBox);

        final List<SplitRow> rows = new ArrayList<SplitRow>();
        final TextView balanceView = Ui.text(activity, "", 14f, R.color.aera_muted, true);
        LinearLayout.LayoutParams balanceParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        balanceParams.topMargin = Ui.dp(activity, 12);
        form.addView(balanceView, balanceParams);

        addSplit.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                addSplitRow(activity, pack, splitsBox, rows, balanceView, null);
                updateBalance(activity, rows, balanceView, pack.currency);
            }
        });

        JSONArray savedSplits = existing == null ? null : existing.optJSONArray("splits");
        if (savedSplits != null) {
            for (int i = 0; i < savedSplits.length(); i++) {
                addSplitRow(activity, pack, splitsBox, rows, balanceView, savedSplits.optJSONObject(i));
            }
        }
        if (rows.isEmpty()) {
            addSplitRow(activity, pack, splitsBox, rows, balanceView, null);
            addSplitRow(activity, pack, splitsBox, rows, balanceView, null);
        }
        updateBalance(activity, rows, balanceView, pack.currency);

        scroll.addView(form);
        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        root.addView(divider(activity));

        // Bottom action bar
        LinearLayout bar = new LinearLayout(activity);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setBackgroundColor(Ui.color(activity, R.color.aera_surface));
        bar.setPadding(Ui.dp(activity, 12), Ui.dp(activity, 10), Ui.dp(activity, 12), Ui.dp(activity, 10));
        if (!isNew) {
            TextView delete = Ui.button(activity, "Delete", R.color.aera_danger_text,
                    R.color.aera_danger_text, true);
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 0.8f);
            params.setMargins(0, 0, Ui.dp(activity, 8), 0);
            bar.addView(delete, params);
            delete.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    confirmDelete(activity, pack, editId, dialog, onChanged);
                }
            });
        }
        TextView cancel = Ui.button(activity, "Cancel", R.color.aera_muted, R.color.aera_muted, true);
        LinearLayout.LayoutParams cancelParams = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        cancelParams.setMargins(0, 0, Ui.dp(activity, 8), 0);
        bar.addView(cancel, cancelParams);
        cancel.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                dialog.dismiss();
            }
        });
        final TextView save = Ui.button(activity, "Save", R.color.aera_primary,
                R.color.aera_on_primary, false);
        bar.addView(save, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.2f));
        root.addView(bar);

        save.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                String dateText = dateField.getText().toString().trim();
                if (!PackData.validDate(dateText)) {
                    toast(activity, "Date must be a real date in the form YYYY-MM-DD.");
                    return;
                }
                if (rows.size() < 2) {
                    toast(activity, "A transaction needs at least two splits.");
                    return;
                }
                JSONArray splits = new JSONArray();
                long sum = 0;
                try {
                    for (SplitRow row : rows) {
                        int position = row.account.getSelectedItemPosition();
                        if (position <= 0 || position > pack.accounts.size()) {
                            toast(activity, "Choose an account for every split.");
                            return;
                        }
                        long cents;
                        try {
                            cents = PackData.parseCents(row.amount.getText().toString());
                        } catch (Exception error) {
                            toast(activity, "Amounts must be decimals with at most 2 places, "
                                    + "for example -12.34.");
                            return;
                        }
                        if (cents == 0) {
                            toast(activity, "Split amounts must not be zero.");
                            return;
                        }
                        sum += cents;
                        JSONObject split = new JSONObject();
                        split.put("account_id", pack.accounts.get(position - 1).id);
                        split.put("amount", PackData.money(cents));
                        split.put("memo", row.memo.getText().toString().trim());
                        splits.put(split);
                    }
                    if (sum != 0) {
                        toast(activity, "Splits must add up to 0.00. Difference: "
                                + PackData.formatMoney(sum, pack.currency) + ".");
                        return;
                    }
                    JSONObject tx = new JSONObject();
                    String txId = isNew ? "m-" + UUID.randomUUID().toString() : editId;
                    tx.put("id", txId);
                    tx.put("date", dateText);
                    tx.put("number", numberField.getText().toString().trim());
                    tx.put("description", descriptionField.getText().toString().trim());
                    tx.put("splits", splits);
                    pack.addOrReplace(isNew ? null : editId, tx);
                    pack.saveSession(activity);
                } catch (Exception error) {
                    toast(activity, "Could not save the transaction: " + error.getMessage());
                    return;
                }
                dialog.dismiss();
                onChanged.run();
                toast(activity, "Saved on the phone. Export the sync file to send it to Aera.");
            }
        });

        dialog.setContentView(root);
        dialog.show();
        Window window = dialog.getWindow();
        if (window != null) {
            window.setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
            window.setBackgroundDrawable(new ColorDrawable(Ui.color(activity, R.color.aera_bg)));
            window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
            window.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        }
    }

    private static void openDatePicker(final MainActivity activity, final EditText dateField) {
        Calendar calendar = Calendar.getInstance();
        String current = dateField.getText().toString().trim();
        if (PackData.validDate(current)) {
            try {
                String[] parts = current.split("-");
                calendar.set(Integer.parseInt(parts[0]), Integer.parseInt(parts[1]) - 1,
                        Integer.parseInt(parts[2]));
            } catch (Exception ignored) {
                // Use today's date when the field text cannot be read.
            }
        }
        DatePickerDialog picker = new DatePickerDialog(activity,
                new DatePickerDialog.OnDateSetListener() {
                    public void onDateSet(DatePicker view, int year, int month, int day) {
                        dateField.setText(String.format(java.util.Locale.US, "%04d-%02d-%02d",
                                year, month + 1, day));
                    }
                }, calendar.get(Calendar.YEAR), calendar.get(Calendar.MONTH),
                calendar.get(Calendar.DAY_OF_MONTH));
        picker.show();
    }

    private static void addSplitRow(final MainActivity activity, final PackData pack,
                                    final LinearLayout splitsBox, final List<SplitRow> rows,
                                    final TextView balanceView, JSONObject existingSplit) {
        final SplitRow row = new SplitRow();
        row.container = new LinearLayout(activity);
        row.container.setOrientation(LinearLayout.VERTICAL);
        row.container.setPadding(Ui.dp(activity, 12), Ui.dp(activity, 8), Ui.dp(activity, 12),
                Ui.dp(activity, 10));
        row.container.setBackground(Ui.roundStroke(activity,
                Ui.color(activity, R.color.aera_surface_alt), 10f,
                Ui.color(activity, R.color.aera_border), 1f));
        LinearLayout.LayoutParams boxParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        boxParams.bottomMargin = Ui.dp(activity, 8);
        row.container.setLayoutParams(boxParams);

        LinearLayout head = new LinearLayout(activity);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        row.header = Ui.text(activity, "Split", 13f, R.color.aera_muted, true);
        head.addView(row.header, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView remove = Ui.text(activity, "Remove", 13f, R.color.aera_danger_text, true);
        remove.setGravity(Gravity.CENTER);
        remove.setMinHeight(Ui.dp(activity, 40));
        remove.setPadding(Ui.dp(activity, 8), 0, Ui.dp(activity, 8), 0);
        remove.setClickable(true);
        head.addView(remove);
        row.container.addView(head);

        row.account = new Spinner(activity);
        List<String> choices = new ArrayList<String>();
        choices.add("Choose account");
        int selected = 0;
        for (int i = 0; i < pack.accounts.size(); i++) {
            PackData.Account account = pack.accounts.get(i);
            choices.add(account.name + accountTypeSuffix(account));
            if (existingSplit != null && account.id.equals(existingSplit.optString("account_id", ""))) {
                selected = i + 1;
            }
        }
        ArrayAdapter<String> adapter = new ArrayAdapter<String>(activity,
                android.R.layout.simple_spinner_item, choices);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        row.account.setAdapter(adapter);
        row.account.setSelection(selected);
        row.account.setMinimumHeight(Ui.dp(activity, 48));
        row.account.setPadding(Ui.dp(activity, 4), 0, Ui.dp(activity, 4), 0);
        row.account.setBackground(Ui.roundStroke(activity, Ui.color(activity, R.color.aera_surface),
                8f, Ui.color(activity, R.color.aera_border), 1f));
        row.container.addView(row.account, Ui.rowParams(activity, 4, 4));

        row.amount = input(activity, "Amount (debit +, credit -)",
                existingSplit != null ? existingSplit.optString("amount", "") : "",
                InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL
                        | InputType.TYPE_NUMBER_FLAG_SIGNED);
        row.container.addView(row.amount, Ui.rowParams(activity, 4, 4));
        row.memo = input(activity, "Memo (optional)",
                existingSplit != null ? existingSplit.optString("memo", "") : "",
                InputType.TYPE_CLASS_TEXT);
        row.container.addView(row.memo, Ui.rowParams(activity, 0, 0));

        rows.add(row);
        splitsBox.addView(row.container);
        renumber(rows);

        row.amount.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            public void afterTextChanged(Editable s) {
                updateBalance(activity, rows, balanceView, pack.currency);
            }
        });
        remove.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                rows.remove(row);
                splitsBox.removeView(row.container);
                renumber(rows);
                updateBalance(activity, rows, balanceView, pack.currency);
            }
        });
    }

    private static String accountTypeSuffix(PackData.Account account) {
        if (account.type == null || account.type.isEmpty()) {
            return "";
        }
        return "  ·  " + account.type;
    }

    private static void renumber(List<SplitRow> rows) {
        for (int i = 0; i < rows.size(); i++) {
            rows.get(i).header.setText("Split " + (i + 1));
        }
    }

    private static void updateBalance(MainActivity activity, List<SplitRow> rows,
                                      TextView balanceView, String currency) {
        long difference = 0;
        boolean clean = rows.size() >= 2;
        for (SplitRow row : rows) {
            String text = row.amount.getText().toString().trim();
            if (text.isEmpty()) {
                clean = false;
                continue;
            }
            try {
                difference += PackData.parseCents(text);
            } catch (Exception error) {
                clean = false;
            }
        }
        if (clean && difference == 0) {
            balanceView.setText("Balanced · splits add up to 0.00");
            balanceView.setTextColor(Ui.color(activity, R.color.aera_success_text));
        } else {
            balanceView.setText("Difference: " + PackData.formatMoney(difference, currency)
                    + (clean ? "" : "  ·  finish every split"));
            balanceView.setTextColor(Ui.color(activity, R.color.aera_danger_text));
        }
    }

    private static void confirmDelete(final MainActivity activity, final PackData pack,
                                      final String id, final Dialog editor,
                                      final Runnable onChanged) {
        new AlertDialog.Builder(activity)
                .setTitle("Delete transaction?")
                .setMessage("This removes the transaction on the phone. Aera refuses the import "
                        + "if the same transaction also changed on the computer.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        try {
                            pack.delete(id);
                            pack.saveSession(activity);
                        } catch (Exception error) {
                            Toast.makeText(activity, "Could not delete: " + error.getMessage(),
                                    Toast.LENGTH_LONG).show();
                            return;
                        }
                        editor.dismiss();
                        onChanged.run();
                        Toast.makeText(activity, "Deleted on the phone. Export the sync file "
                                + "to send it to Aera.", Toast.LENGTH_LONG).show();
                    }
                })
                .show();
    }

    private static View divider(MainActivity activity) {
        View view = new View(activity);
        view.setBackgroundColor(Ui.color(activity, R.color.aera_border));
        view.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, Ui.dp(activity, 1))));
        return view;
    }

    private static TextView label(MainActivity activity, String text) {
        TextView view = Ui.text(activity, text, 12f, R.color.aera_muted, true);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = Ui.dp(activity, 12);
        params.bottomMargin = Ui.dp(activity, 4);
        view.setLayoutParams(params);
        return view;
    }

    private static EditText input(MainActivity activity, String hint, String initial, int inputType) {
        EditText field = new EditText(activity);
        field.setHint(hint);
        field.setText(initial);
        field.setInputType(inputType);
        field.setSingleLine(true);
        field.setTextSize(15f);
        field.setTextColor(Ui.color(activity, R.color.aera_text));
        field.setHintTextColor(Ui.color(activity, R.color.aera_muted));
        field.setPadding(Ui.dp(activity, 12), Ui.dp(activity, 12), Ui.dp(activity, 12), Ui.dp(activity, 12));
        field.setMinHeight(Ui.dp(activity, 48));
        field.setBackground(Ui.roundStroke(activity, Ui.color(activity, R.color.aera_surface_alt),
                8f, Ui.color(activity, R.color.aera_border), 1f));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.bottomMargin = Ui.dp(activity, 4);
        field.setLayoutParams(params);
        return field;
    }

    private static void toast(MainActivity activity, String message) {
        Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
    }
}
