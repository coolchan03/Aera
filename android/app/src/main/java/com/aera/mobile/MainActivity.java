package com.aera.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Aera Mobile: a small companion app for the Aera desktop two-way sync.
 *
 * It opens a sync pack JSON file exported by Aera, shows accounts and transactions, lets the user
 * add, edit and delete transactions offline, and exports the pack again for import on the desktop.
 * All conflict checks happen on the desktop. Nothing here posts to a ledger by itself.
 */
public class MainActivity extends Activity {
    private static final int REQ_OPEN = 1001;
    private static final int REQ_SAVE = 1002;
    private static final String FORMAT = "aera.mobile-sync/v1";
    private static final Pattern DATE = Pattern.compile("^\\d{4}-\\d{2}-\\d{2}$");

    private JSONObject pack;
    private String openedRevision = "";
    private String pendingExportText = "";
    private final Set<String> originalIds = new HashSet<String>();
    private final List<JSONObject> shown = new ArrayList<JSONObject>();
    private final List<String> accountIds = new ArrayList<String>();
    private final List<String> accountNames = new ArrayList<String>();

    private TextView statusView;
    private ListView listView;

    private static class SplitRow {
        Spinner account;
        EditText amount;
        EditText memo;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(12);
        root.setPadding(pad, pad, pad, pad);

        statusView = new TextView(this);
        statusView.setText("No file open. Open a sync file exported from Aera.");
        statusView.setPadding(0, 0, 0, dp(8));
        root.addView(statusView);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        Button open = new Button(this);
        open.setText("Open sync file");
        open.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chooseFile();
            }
        });
        Button save = new Button(this);
        save.setText("Export sync file");
        save.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chooseExportFile();
            }
        });
        Button add = new Button(this);
        add.setText("New transaction");
        add.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                editTransaction(-1);
            }
        });
        buttons.addView(open);
        buttons.addView(save);
        buttons.addView(add);
        root.addView(buttons);

        listView = new ListView(this);
        listView.setOnItemClickListener(new android.widget.AdapterView.OnItemClickListener() {
            public void onItemClick(android.widget.AdapterView<?> parent, View view, int position, long id) {
                editTransaction(position);
            }
        });
        listView.setOnItemLongClickListener(new android.widget.AdapterView.OnItemLongClickListener() {
            public boolean onItemLongClick(android.widget.AdapterView<?> parent, View view, int position, long id) {
                confirmDelete(position);
                return true;
            }
        });
        root.addView(listView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT));

        setContentView(root);
        refreshList();
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    // ----- Opening and saving the sync pack file -----

    private void chooseFile() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"application/json", "text/plain"});
        startActivityForResult(intent, REQ_OPEN);
    }

    private void chooseExportFile() {
        if (pack == null) {
            showError("Open a sync file first.");
            return;
        }
        try {
            JSONObject out = new JSONObject(pack.toString());
            out.put("base_revision", openedRevision);
            out.put("exported_at", nowUtc());
            if (out.optJSONArray("deleted_transactions") == null) {
                out.put("deleted_transactions", new JSONArray());
            }
            pendingExportText = out.toString(2);
        } catch (Exception error) {
            showError("Could not prepare the sync file: " + error.getMessage());
            return;
        }
        String stamp = new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date());
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/json");
        intent.putExtra(Intent.EXTRA_TITLE, "aera-mobile-" + stamp + ".json");
        startActivityForResult(intent, REQ_SAVE);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        Uri uri = data.getData();
        if (requestCode == REQ_OPEN) {
            loadPack(uri);
        } else if (requestCode == REQ_SAVE) {
            writeExport(uri);
        }
    }

    private void loadPack(Uri uri) {
        String text;
        try {
            text = readText(uri);
        } catch (Exception error) {
            showError("Could not read the file: " + error.getMessage());
            return;
        }
        try {
            JSONObject parsed = new JSONObject(text);
            if (!FORMAT.equals(parsed.optString("format", ""))) {
                throw new IllegalArgumentException("This is not an Aera mobile sync file. Format must be " + FORMAT + ".");
            }
            JSONArray accounts = parsed.optJSONArray("accounts");
            JSONArray transactions = parsed.optJSONArray("transactions");
            if (accounts == null || transactions == null) {
                throw new IllegalArgumentException("The sync file has no accounts or transactions list.");
            }
            for (int i = 0; i < accounts.length(); i++) {
                JSONObject account = accounts.optJSONObject(i);
                if (account == null || account.optString("id", "").isEmpty()) {
                    throw new IllegalArgumentException("An account has no id.");
                }
            }
            for (int i = 0; i < transactions.length(); i++) {
                JSONObject tx = transactions.optJSONObject(i);
                if (tx == null || tx.optString("id", "").isEmpty()) {
                    throw new IllegalArgumentException("A transaction has no id.");
                }
            }
            if (parsed.optJSONArray("deleted_transactions") == null) {
                parsed.put("deleted_transactions", new JSONArray());
            }
            setPack(parsed);
            JSONObject company = parsed.optJSONObject("company");
            String companyName = company == null ? "company" : company.optString("name", "company");
            Toast.makeText(this, "Opened " + companyName
                    + ". Edit, then export the sync file.", Toast.LENGTH_LONG).show();
        } catch (Exception error) {
            showError("Could not open the sync file: " + error.getMessage());
        }
    }

    private void setPack(JSONObject parsed) throws Exception {
        pack = parsed;
        openedRevision = parsed.optString("revision", "");
        originalIds.clear();
        JSONArray transactions = parsed.optJSONArray("transactions");
        if (transactions != null) {
            for (int i = 0; i < transactions.length(); i++) {
                JSONObject tx = transactions.optJSONObject(i);
                if (tx != null) {
                    originalIds.add(tx.optString("id", ""));
                }
            }
        }
        accountIds.clear();
        accountNames.clear();
        JSONArray accounts = parsed.optJSONArray("accounts");
        if (accounts != null) {
            for (int i = 0; i < accounts.length(); i++) {
                JSONObject account = accounts.optJSONObject(i);
                if (account != null) {
                    accountIds.add(account.optString("id", ""));
                    accountNames.add(account.optString("name", account.optString("id", "")));
                }
            }
        }
        refreshList();
        updateStatus();
    }

    private void writeExport(Uri uri) {
        if (pendingExportText.isEmpty()) {
            return;
        }
        try {
            OutputStream stream = getContentResolver().openOutputStream(uri, "wt");
            if (stream == null) {
                throw new IllegalStateException("The chosen location could not be opened for writing.");
            }
            try {
                stream.write(pendingExportText.getBytes("UTF-8"));
                stream.flush();
            } finally {
                stream.close();
            }
            pendingExportText = "";
            Toast.makeText(this, "Sync file saved. Copy it to the computer and import it in Aera.", Toast.LENGTH_LONG).show();
        } catch (Exception error) {
            showError("Could not save the sync file: " + error.getMessage());
        }
    }

    private String readText(Uri uri) throws Exception {
        InputStream stream = getContentResolver().openInputStream(uri);
        if (stream == null) {
            throw new IllegalStateException("The file could not be opened.");
        }
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int count;
            while ((count = stream.read(buffer)) != -1) {
                out.write(buffer, 0, count);
            }
            return out.toString("UTF-8");
        } finally {
            stream.close();
        }
    }

    private static String nowUtc() {
        SimpleDateFormat format = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
        format.setTimeZone(TimeZone.getTimeZone("UTC"));
        return format.format(new Date());
    }

    private static String today() {
        return new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date());
    }

    // ----- Views -----

    private void updateStatus() {
        if (pack == null) {
            statusView.setText("No file open. Open a sync file exported from Aera.");
            return;
        }
        JSONObject company = pack.optJSONObject("company");
        String name = company == null ? "(no company name)" : company.optString("name", "(no company name)");
        JSONArray transactions = pack.optJSONArray("transactions");
        int txCount = transactions == null ? 0 : transactions.length();
        statusView.setText(name + "\nRevision " + openedRevision + " | " + accountIds.size()
                + " account(s) | " + txCount + " transaction(s). Tap a transaction to edit; long press to delete.");
    }

    private void refreshList() {
        shown.clear();
        List<String> labels = new ArrayList<String>();
        if (pack != null) {
            JSONArray transactions = pack.optJSONArray("transactions");
            if (transactions != null) {
                for (int i = 0; i < transactions.length(); i++) {
                    JSONObject tx = transactions.optJSONObject(i);
                    if (tx == null) {
                        continue;
                    }
                    shown.add(tx);
                    String description = tx.optString("description", "");
                    if (description.isEmpty()) {
                        description = "(no description)";
                    }
                    labels.add(tx.optString("date", "?") + "  |  " + description + "  |  "
                            + money(positiveTotalCents(tx)) + "  |  " + accountSummary(tx));
                }
            }
        }
        ArrayAdapter<String> adapter = new ArrayAdapter<String>(this,
                android.R.layout.simple_list_item_1, labels);
        listView.setAdapter(adapter);
    }

    private String accountName(String id) {
        int index = accountIds.indexOf(id);
        return index >= 0 ? accountNames.get(index) : id;
    }

    private String accountSummary(JSONObject tx) {
        JSONArray splits = tx.optJSONArray("splits");
        if (splits == null) {
            return "";
        }
        StringBuilder builder = new StringBuilder();
        for (int i = 0; i < splits.length(); i++) {
            JSONObject split = splits.optJSONObject(i);
            if (split == null) {
                continue;
            }
            if (builder.length() > 0) {
                builder.append(", ");
            }
            builder.append(accountName(split.optString("account_id", "")));
        }
        return builder.toString();
    }

    private long positiveTotalCents(JSONObject tx) {
        long total = 0;
        JSONArray splits = tx.optJSONArray("splits");
        if (splits == null) {
            return 0;
        }
        for (int i = 0; i < splits.length(); i++) {
            JSONObject split = splits.optJSONObject(i);
            if (split == null) {
                continue;
            }
            try {
                long cents = parseCents(split.optString("amount", ""));
                if (cents > 0) {
                    total += cents;
                }
            } catch (Exception ignored) {
                // A damaged split is shown in the editor; it adds nothing to the list total.
            }
        }
        return total;
    }

    // ----- Transaction editor -----

    private void editTransaction(final int index) {
        if (pack == null) {
            showError("Open a sync file first.");
            return;
        }
        final JSONObject existing = index >= 0 && index < shown.size() ? shown.get(index) : null;

        final LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        form.setPadding(pad, pad, pad, pad);

        final EditText dateField = textField("YYYY-MM-DD",
                existing != null ? existing.optString("date", "") : today());
        final EditText numberField = textField("Optional reference number",
                existing != null ? existing.optString("number", "") : "");
        final EditText descriptionField = textField("Description",
                existing != null ? existing.optString("description", "") : "");

        form.addView(caption("Date"));
        form.addView(dateField);
        form.addView(caption("Number"));
        form.addView(numberField);
        form.addView(caption("Description"));
        form.addView(descriptionField);
        form.addView(caption("Splits. Debit is positive, credit is negative. Amounts must add up to 0.00."));

        final LinearLayout splitsBox = new LinearLayout(this);
        splitsBox.setOrientation(LinearLayout.VERTICAL);
        form.addView(splitsBox);

        final List<SplitRow> rows = new ArrayList<SplitRow>();
        Button addSplit = new Button(this);
        addSplit.setText("Add split");
        addSplit.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                rows.add(addSplitRow(splitsBox, null));
            }
        });
        form.addView(addSplit);

        if (existing != null) {
            JSONArray splits = existing.optJSONArray("splits");
            if (splits != null) {
                for (int i = 0; i < splits.length(); i++) {
                    rows.add(addSplitRow(splitsBox, splits.optJSONObject(i)));
                }
            }
        }
        if (rows.isEmpty()) {
            rows.add(addSplitRow(splitsBox, null));
            rows.add(addSplitRow(splitsBox, null));
        }

        ScrollView scroll = new ScrollView(this);
        scroll.addView(form);

        AlertDialog.Builder builder = new AlertDialog.Builder(this);
        builder.setTitle(existing == null ? "New transaction" : "Edit transaction");
        builder.setView(scroll);
        builder.setNegativeButton("Cancel", null);
        if (existing != null) {
            builder.setNeutralButton("Delete", null);
        }
        builder.setPositiveButton("Save", null);
        final AlertDialog dialog = builder.create();
        dialog.show();

        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                String dateText = dateField.getText().toString().trim();
                if (!validDate(dateText)) {
                    toast("Date must be a real date in the form YYYY-MM-DD.");
                    return;
                }
                if (rows.size() < 2) {
                    toast("A transaction needs at least two splits.");
                    return;
                }
                JSONArray splits = new JSONArray();
                long sum = 0;
                try {
                    for (SplitRow row : rows) {
                        int position = row.account.getSelectedItemPosition();
                        if (position <= 0 || position > accountIds.size()) {
                            toast("Choose an account for every split.");
                            return;
                        }
                        String accountId = accountIds.get(position - 1);
                        String amountText = row.amount.getText().toString().trim();
                        long cents;
                        try {
                            cents = parseCents(amountText);
                        } catch (Exception error) {
                            toast("Split amount must be a decimal with at most 2 places, for example -12.34.");
                            return;
                        }
                        if (cents == 0) {
                            toast("Split amounts must not be zero.");
                            return;
                        }
                        sum += cents;
                        JSONObject split = new JSONObject();
                        split.put("account_id", accountId);
                        split.put("amount", money(cents));
                        split.put("memo", row.memo.getText().toString().trim());
                        splits.put(split);
                    }
                    if (sum != 0) {
                        toast("Split amounts must add up to 0.00. They add up to " + money(sum) + ".");
                        return;
                    }
                    JSONObject tx = new JSONObject();
                    tx.put("date", dateText);
                    tx.put("number", numberField.getText().toString().trim());
                    tx.put("description", descriptionField.getText().toString().trim());
                    tx.put("splits", splits);
                    JSONArray transactions = pack.optJSONArray("transactions");
                    if (transactions == null) {
                        transactions = new JSONArray();
                        pack.put("transactions", transactions);
                    }
                    if (existing == null) {
                        tx.put("id", "m-" + UUID.randomUUID().toString());
                        transactions.put(tx);
                    } else {
                        tx.put("id", existing.optString("id", ""));
                        int found = -1;
                        for (int i = 0; i < transactions.length(); i++) {
                            if (transactions.optJSONObject(i) == existing) {
                                found = i;
                                break;
                            }
                        }
                        if (found >= 0) {
                            transactions.put(found, tx);
                        } else {
                            transactions.put(tx);
                        }
                    }
                } catch (Exception error) {
                    toast("Could not save the transaction: " + error.getMessage());
                    return;
                }
                dialog.dismiss();
                refreshList();
                updateStatus();
                toast("Saved on the phone. Export the sync file to send it back to Aera.");
            }
        });

        if (existing != null) {
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    dialog.dismiss();
                    confirmDelete(index);
                }
            });
        }
    }

    private SplitRow addSplitRow(LinearLayout box, JSONObject split) {
        SplitRow row = new SplitRow();
        LinearLayout container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);
        container.setPadding(0, dp(8), 0, dp(4));

        container.addView(caption("Account"));
        row.account = new Spinner(this);
        List<String> choices = new ArrayList<String>();
        choices.add("Choose account");
        choices.addAll(accountNames);
        ArrayAdapter<String> spinnerAdapter = new ArrayAdapter<String>(this,
                android.R.layout.simple_spinner_item, choices);
        spinnerAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        row.account.setAdapter(spinnerAdapter);
        int selected = 0;
        if (split != null) {
            int index = accountIds.indexOf(split.optString("account_id", ""));
            if (index >= 0) {
                selected = index + 1;
            }
        }
        row.account.setSelection(selected);
        container.addView(row.account);

        row.amount = textField("Amount (debit +, credit -)",
                split != null ? split.optString("amount", "") : "");
        container.addView(row.amount);

        row.memo = textField("Memo (optional)",
                split != null ? split.optString("memo", "") : "");
        container.addView(row.memo);

        box.addView(container);
        return row;
    }

    private void confirmDelete(final int index) {
        if (pack == null || index < 0 || index >= shown.size()) {
            return;
        }
        final String id = shown.get(index).optString("id", "");
        new AlertDialog.Builder(this)
                .setTitle("Delete transaction?")
                .setMessage("This removes the transaction on the phone. Aera refuses the import if the same transaction also changed on the desktop.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        deleteTransaction(id);
                    }
                })
                .show();
    }

    private void deleteTransaction(String id) {
        if (pack == null) {
            return;
        }
        try {
            JSONArray transactions = pack.optJSONArray("transactions");
            JSONArray kept = new JSONArray();
            if (transactions != null) {
                for (int i = 0; i < transactions.length(); i++) {
                    JSONObject tx = transactions.optJSONObject(i);
                    if (tx == null) {
                        continue;
                    }
                    if (!id.equals(tx.optString("id", ""))) {
                        kept.put(tx);
                    }
                }
            }
            pack.put("transactions", kept);
            if (originalIds.contains(id)) {
                JSONArray deleted = pack.optJSONArray("deleted_transactions");
                if (deleted == null) {
                    deleted = new JSONArray();
                }
                deleted.put(id);
                pack.put("deleted_transactions", deleted);
            }
        } catch (Exception error) {
            showError("Could not delete the transaction: " + error.getMessage());
            return;
        }
        refreshList();
        updateStatus();
        toast("Deleted on the phone. Export the sync file to send it back to Aera.");
    }

    // ----- Small helpers -----

    private EditText textField(String hint, String initial) {
        EditText field = new EditText(this);
        field.setHint(hint);
        field.setText(initial);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        return field;
    }

    private TextView caption(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setPadding(0, dp(8), 0, 0);
        return view;
    }

    private static boolean validDate(String text) {
        if (!DATE.matcher(text).matches()) {
            return false;
        }
        SimpleDateFormat format = new SimpleDateFormat("yyyy-MM-dd", Locale.US);
        format.setLenient(false);
        try {
            format.parse(text);
            return true;
        } catch (Exception error) {
            return false;
        }
    }

    /** Exact cents from a decimal string with at most 2 places. Throws on anything else. */
    private static long parseCents(String text) {
        String clean = text.trim();
        if (clean.isEmpty()) {
            throw new IllegalArgumentException("empty amount");
        }
        BigDecimal value = new BigDecimal(clean);
        BigDecimal cents = value.movePointRight(2).setScale(0, RoundingMode.UNNECESSARY);
        return cents.longValueExact();
    }

    private static String money(long cents) {
        return BigDecimal.valueOf(cents, 2).toPlainString();
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
    }

    private void showError(String message) {
        new AlertDialog.Builder(this)
                .setTitle("Aera Mobile")
                .setMessage(message)
                .setPositiveButton("OK", null)
                .show();
    }
}
