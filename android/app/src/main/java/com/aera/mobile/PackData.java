package com.aera.mobile;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.text.DecimalFormat;
import java.text.DecimalFormatSymbols;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.TreeMap;

/**
 * In-memory model of an Aera mobile sync pack (format aera.mobile-sync/v1) plus local session
 * persistence. Transactions can be added, edited and deleted here. Accounts, invoices, bills and
 * payroll are read-only on the phone and are kept unchanged in the JSON on export.
 */
public class PackData {
    public static final String FORMAT = "aera.mobile-sync/v1";
    private static final String SESSION_FILE = "current-pack.json";

    public static class Account {
        public String id = "";
        public String name = "";
        public String type = "";
        public String parentId = "";
        public boolean placeholder;
    }

    public static class Split {
        public String accountId = "";
        public String memo = "";
        public long cents;
    }

    public static class Txn {
        public String id = "";
        public String date = "";
        public String number = "";
        public String description = "";
        public final List<Split> splits = new ArrayList<Split>();
        public long totalCents;
    }

    public static class Invoice {
        public String id = "";
        public String number = "";
        public String partyName = "";
        public String date = "";
        public String dueDate = "";
        public String status = "";
        public long totalCents;
        public long balanceCents;
    }

    public static class PayrollRun {
        public String id = "";
        public String periodEnd = "";
        public String year = "";
        public int employeeCount;
        public long grossCents;
        public long netCents;
        public long employeeTaxesCents;
        public long employerTaxesCents;
    }

    public static class MonthPoint {
        public String key = "";
        public String label = "";
        public long incomeCents;
        public long expenseCents;
    }

    public JSONObject root;
    public String openedRevision = "";
    public String companyName = "";
    public String currency = "USD";
    public final Set<String> originalIds = new LinkedHashSet<String>();
    public final Map<String, String> baseline = new LinkedHashMap<String, String>();
    public final List<Account> accounts = new ArrayList<Account>();
    public final List<Txn> transactions = new ArrayList<Txn>();
    public final List<Invoice> invoices = new ArrayList<Invoice>();
    public final List<Invoice> bills = new ArrayList<Invoice>();
    public final List<PayrollRun> payroll = new ArrayList<PayrollRun>();
    public String lastSavedText = "";
    public String lastExportedText = "";

    public boolean isOpen() {
        return root != null;
    }

    // ----- Open, validate, restore -----

    public void openText(String text) throws Exception {
        JSONObject parsed = new JSONObject(text);
        validateStructure(parsed);
        root = parsed;
        openedRevision = parsed.optString("revision", "");
        originalIds.clear();
        baseline.clear();
        JSONArray list = parsed.getJSONArray("transactions");
        for (int i = 0; i < list.length(); i++) {
            JSONObject tx = list.getJSONObject(i);
            String id = tx.optString("id", "");
            originalIds.add(id);
            baseline.put(id, canonical(tx));
        }
        lastSavedText = "";
        lastExportedText = "";
        buildModels();
    }

    private static void validateStructure(JSONObject parsed) {
        if (!FORMAT.equals(parsed.optString("format", ""))) {
            throw new IllegalArgumentException("This is not an Aera mobile sync file. Format must be "
                    + FORMAT + ".");
        }
        JSONArray accountList = parsed.optJSONArray("accounts");
        JSONArray txnList = parsed.optJSONArray("transactions");
        if (accountList == null || txnList == null) {
            throw new IllegalArgumentException("The sync file has no accounts or transactions list.");
        }
        for (int i = 0; i < accountList.length(); i++) {
            JSONObject account = accountList.optJSONObject(i);
            if (account == null || account.optString("id", "").isEmpty()) {
                throw new IllegalArgumentException("Account " + (i + 1) + " has no id.");
            }
        }
        for (int i = 0; i < txnList.length(); i++) {
            JSONObject tx = txnList.optJSONObject(i);
            if (tx == null || tx.optString("id", "").isEmpty()) {
                throw new IllegalArgumentException("Transaction " + (i + 1) + " has no id.");
            }
            if (tx.optJSONArray("splits") == null) {
                throw new IllegalArgumentException("Transaction " + tx.optString("id", "?")
                        + " has no splits list.");
            }
        }
        if (!parsed.has("deleted_transactions") || parsed.optJSONArray("deleted_transactions") == null) {
            try {
                parsed.put("deleted_transactions", new JSONArray());
            } catch (Exception error) {
                throw new IllegalArgumentException("The sync file cannot be updated.");
            }
        }
    }

    public void saveSession(Context context) {
        if (root == null) {
            return;
        }
        try {
            JSONObject wrapper = new JSONObject();
            wrapper.put("opened_revision", openedRevision);
            JSONArray ids = new JSONArray();
            for (String id : originalIds) {
                ids.put(id);
            }
            wrapper.put("original_ids", ids);
            JSONObject snapshot = new JSONObject();
            for (Map.Entry<String, String> entry : baseline.entrySet()) {
                snapshot.put(entry.getKey(), entry.getValue());
            }
            wrapper.put("baseline", snapshot);
            wrapper.put("pack", root);
            wrapper.put("saved_at", nowLocal());
            wrapper.put("exported_at_local", lastExportedText);
            File file = new File(context.getFilesDir(), SESSION_FILE);
            FileOutputStream stream = new FileOutputStream(file);
            try {
                stream.write(wrapper.toString().getBytes(StandardCharsets.UTF_8));
                stream.flush();
            } finally {
                stream.close();
            }
            lastSavedText = nowLocal();
        } catch (Exception ignored) {
            // The open pack stays usable in memory even if the phone cannot save a local copy.
        }
    }

    public static PackData restoreSession(Context context) {
        try {
            File file = new File(context.getFilesDir(), SESSION_FILE);
            if (!file.isFile()) {
                return null;
            }
            String text = readStream(new java.io.FileInputStream(file));
            JSONObject wrapper = new JSONObject(text);
            JSONObject pack = wrapper.optJSONObject("pack");
            if (pack == null) {
                return null;
            }
            validateStructure(pack);
            PackData data = new PackData();
            data.root = pack;
            data.openedRevision = wrapper.optString("opened_revision", "");
            JSONArray ids = wrapper.optJSONArray("original_ids");
            if (ids != null) {
                for (int i = 0; i < ids.length(); i++) {
                    String id = ids.optString(i, "");
                    if (!id.isEmpty()) {
                        data.originalIds.add(id);
                    }
                }
            }
            JSONObject snapshot = wrapper.optJSONObject("baseline");
            if (snapshot != null) {
                JSONArray names = snapshot.names();
                if (names != null) {
                    for (int i = 0; i < names.length(); i++) {
                        String key = names.optString(i, "");
                        data.baseline.put(key, snapshot.optString(key, ""));
                    }
                }
            }
            data.lastSavedText = wrapper.optString("saved_at", "");
            data.lastExportedText = wrapper.optString("exported_at_local", "");
            data.buildModels();
            return data;
        } catch (Exception error) {
            return null;
        }
    }

    public static String readStream(InputStream stream) throws Exception {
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

    // ----- Model building -----

    public void buildModels() throws Exception {
        accounts.clear();
        transactions.clear();
        invoices.clear();
        bills.clear();
        payroll.clear();
        if (root == null) {
            return;
        }
        JSONObject company = root.optJSONObject("company");
        companyName = company == null ? "Company" : company.optString("name", "Company");
        currency = company == null ? "USD" : company.optString("currency", "USD");
        if (companyName.trim().isEmpty()) {
            companyName = "Company";
        }
        if (currency.trim().isEmpty()) {
            currency = "USD";
        }
        JSONArray accountList = root.optJSONArray("accounts");
        if (accountList != null) {
            for (int i = 0; i < accountList.length(); i++) {
                JSONObject raw = accountList.optJSONObject(i);
                if (raw == null) {
                    continue;
                }
                Account account = new Account();
                account.id = raw.optString("id", "");
                account.name = raw.optString("name", account.id);
                account.type = raw.optString("type", "").toUpperCase(Locale.US);
                account.parentId = raw.optString("parent_id", "");
                account.placeholder = raw.optBoolean("placeholder", false);
                accounts.add(account);
            }
        }
        JSONArray txnList = root.optJSONArray("transactions");
        if (txnList != null) {
            for (int i = 0; i < txnList.length(); i++) {
                JSONObject raw = txnList.optJSONObject(i);
                if (raw == null) {
                    continue;
                }
                Txn txn = new Txn();
                txn.id = raw.optString("id", "");
                txn.date = raw.optString("date", "");
                txn.number = raw.optString("number", "");
                txn.description = raw.optString("description", "");
                JSONArray splitList = raw.optJSONArray("splits");
                if (splitList != null) {
                    for (int j = 0; j < splitList.length(); j++) {
                        JSONObject rawSplit = splitList.optJSONObject(j);
                        if (rawSplit == null) {
                            continue;
                        }
                        Split split = new Split();
                        split.accountId = rawSplit.optString("account_id", "");
                        split.memo = rawSplit.optString("memo", "");
                        split.cents = parseCentsSafe(rawSplit.optString("amount", "0"));
                        if (split.cents > 0) {
                            txn.totalCents += split.cents;
                        }
                        txn.splits.add(split);
                    }
                }
                transactions.add(txn);
            }
        }
        readInvoices(root.optJSONArray("invoices"), invoices);
        readInvoices(root.optJSONArray("bills"), bills);
        JSONArray payrollList = root.optJSONArray("payroll");
        if (payrollList != null) {
            for (int i = 0; i < payrollList.length(); i++) {
                JSONObject raw = payrollList.optJSONObject(i);
                if (raw == null) {
                    continue;
                }
                PayrollRun run = new PayrollRun();
                run.id = raw.optString("id", "");
                run.periodEnd = raw.optString("period_end", "");
                run.year = raw.optString("year", "");
                run.employeeCount = raw.optInt("employee_count", 0);
                run.grossCents = parseCentsSafe(raw.optString("gross", "0"));
                run.netCents = parseCentsSafe(raw.optString("net", "0"));
                run.employeeTaxesCents = parseCentsSafe(raw.optString("employee_taxes", "0"));
                run.employerTaxesCents = parseCentsSafe(raw.optString("employer_taxes", "0"));
                payroll.add(run);
            }
        }
        java.util.Collections.sort(transactions, new java.util.Comparator<Txn>() {
            public int compare(Txn left, Txn right) {
                int byDate = right.date.compareTo(left.date);
                return byDate != 0 ? byDate : right.id.compareTo(left.id);
            }
        });
    }

    private static void readInvoices(JSONArray list, List<Invoice> target) {
        if (list == null) {
            return;
        }
        for (int i = 0; i < list.length(); i++) {
            JSONObject raw = list.optJSONObject(i);
            if (raw == null) {
                continue;
            }
            Invoice invoice = new Invoice();
            invoice.id = raw.optString("id", "");
            invoice.number = raw.optString("number", "");
            invoice.partyName = raw.optString("party_name", raw.optString("party", ""));
            invoice.date = raw.optString("date", "");
            invoice.dueDate = raw.optString("due_date", "");
            invoice.status = raw.optString("status", "");
            invoice.totalCents = parseCentsSafe(raw.optString("total", "0"));
            invoice.balanceCents = parseCentsSafe(raw.optString("balance", "0"));
            target.add(invoice);
        }
    }

    public Account account(String id) {
        for (Account account : accounts) {
            if (account.id.equals(id)) {
                return account;
            }
        }
        return null;
    }

    public String accountName(String id) {
        Account account = account(id);
        return account == null ? id : account.name;
    }

    public JSONObject transactionJson(String id) {
        if (root == null || id == null) {
            return null;
        }
        JSONArray list = root.optJSONArray("transactions");
        if (list == null) {
            return null;
        }
        for (int i = 0; i < list.length(); i++) {
            JSONObject tx = list.optJSONObject(i);
            if (tx != null && id.equals(tx.optString("id", ""))) {
                return tx;
            }
        }
        return null;
    }

    // ----- Editing -----

    private static String canonical(JSONObject tx) {
        JSONArray splits = tx.optJSONArray("splits");
        List<String> rows = new ArrayList<String>();
        if (splits != null) {
            for (int i = 0; i < splits.length(); i++) {
                JSONObject split = splits.optJSONObject(i);
                if (split != null) {
                    rows.add(split.optString("account_id", "") + "\u001f"
                            + split.optString("amount", "") + "\u001f" + split.optString("memo", ""));
                }
            }
        }
        java.util.Collections.sort(rows);
        StringBuilder all = new StringBuilder();
        all.append(tx.optString("date", "")).append('\u001e');
        all.append(tx.optString("number", "")).append('\u001e');
        all.append(tx.optString("description", ""));
        for (String row : rows) {
            all.append('\u001e').append(row);
        }
        return all.toString();
    }

    public void addOrReplace(String existingId, JSONObject tx) throws Exception {
        JSONArray list = root.getJSONArray("transactions");
        boolean replaced = false;
        if (existingId != null) {
            for (int i = 0; i < list.length(); i++) {
                JSONObject current = list.optJSONObject(i);
                if (current != null && existingId.equals(current.optString("id", ""))) {
                    list.put(i, tx);
                    replaced = true;
                    break;
                }
            }
        }
        if (!replaced) {
            list.put(tx);
        }
        buildModels();
    }

    public void delete(String id) throws Exception {
        JSONArray list = root.getJSONArray("transactions");
        JSONArray kept = new JSONArray();
        for (int i = 0; i < list.length(); i++) {
            JSONObject tx = list.optJSONObject(i);
            if (tx != null && !id.equals(tx.optString("id", ""))) {
                kept.put(tx);
            }
        }
        root.put("transactions", kept);
        if (originalIds.contains(id)) {
            JSONArray deleted = root.optJSONArray("deleted_transactions");
            if (deleted == null) {
                deleted = new JSONArray();
            }
            boolean present = false;
            for (int i = 0; i < deleted.length(); i++) {
                if (id.equals(deleted.optString(i, ""))) {
                    present = true;
                    break;
                }
            }
            if (!present) {
                deleted.put(id);
            }
            root.put("deleted_transactions", deleted);
        }
        buildModels();
    }

    public int pendingAdded() {
        int count = 0;
        for (Txn txn : transactions) {
            if (!originalIds.contains(txn.id)) {
                count++;
            }
        }
        return count;
    }

    public int pendingEdited() {
        int count = 0;
        for (Txn txn : transactions) {
            if (originalIds.contains(txn.id)) {
                JSONObject raw = transactionJson(txn.id);
                if (raw != null && !canonical(raw).equals(baseline.get(txn.id))) {
                    count++;
                }
            }
        }
        return count;
    }

    public int pendingDeleted() {
        int count = 0;
        Set<String> current = new LinkedHashSet<String>();
        for (Txn txn : transactions) {
            current.add(txn.id);
        }
        for (String id : originalIds) {
            if (!current.contains(id)) {
                count++;
            }
        }
        return count;
    }

    public int pendingChanges() {
        return pendingAdded() + pendingEdited() + pendingDeleted();
    }

    public JSONObject exportObject() throws Exception {
        JSONObject out = new JSONObject(root.toString());
        out.put("base_revision", openedRevision);
        out.put("exported_at", nowUtc());
        out.put("revision", out.optString("revision", ""));
        if (out.optJSONArray("deleted_transactions") == null) {
            out.put("deleted_transactions", new JSONArray());
        }
        return out;
    }

    // ----- Balances and reports -----

    public Map<String, Long> accountBalances() {
        Map<String, Long> balances = new HashMap<String, Long>();
        for (Txn txn : transactions) {
            for (Split split : txn.splits) {
                Long current = balances.get(split.accountId);
                balances.put(split.accountId, (current == null ? 0L : current) + split.cents);
            }
        }
        return balances;
    }

    public long totalForTypes(String... types) {
        Map<String, Long> balances = accountBalances();
        long total = 0;
        for (Account account : accounts) {
            for (String type : types) {
                if (account.type.equals(type)) {
                    Long value = balances.get(account.id);
                    total += value == null ? 0L : value;
                }
            }
        }
        return total;
    }

    public long cashTotal() {
        return totalForTypes("BANK", "CASH");
    }

    public long incomeTotal() {
        return -totalForTypes("INCOME");
    }

    public long expenseTotal() {
        return totalForTypes("EXPENSE");
    }

    public long netIncome() {
        return incomeTotal() - expenseTotal();
    }

    public List<MonthPoint> monthly(int maxMonths) {
        Map<String, String> types = new HashMap<String, String>();
        for (Account account : accounts) {
            types.put(account.id, account.type);
        }
        TreeMap<String, long[]> totals = new TreeMap<String, long[]>();
        for (Txn txn : transactions) {
            String month = txn.date.length() >= 7 ? txn.date.substring(0, 7) : "";
            if (month.isEmpty()) {
                continue;
            }
            long[] bucket = totals.get(month);
            if (bucket == null) {
                bucket = new long[2];
                totals.put(month, bucket);
            }
            for (Split split : txn.splits) {
                String type = types.get(split.accountId);
                if ("INCOME".equals(type)) {
                    bucket[0] += -split.cents;
                } else if ("EXPENSE".equals(type)) {
                    bucket[1] += split.cents;
                }
            }
        }
        List<MonthPoint> points = new ArrayList<MonthPoint>();
        for (Map.Entry<String, long[]> entry : totals.entrySet()) {
            MonthPoint point = new MonthPoint();
            point.key = entry.getKey();
            point.label = monthLabel(entry.getKey());
            point.incomeCents = Math.max(0, entry.getValue()[0]);
            point.expenseCents = Math.max(0, entry.getValue()[1]);
            points.add(point);
        }
        while (points.size() > maxMonths) {
            points.remove(0);
        }
        return points;
    }

    private static String monthLabel(String key) {
        try {
            SimpleDateFormat input = new SimpleDateFormat("yyyy-MM", Locale.US);
            input.setLenient(false);
            Date date = input.parse(key);
            return new SimpleDateFormat("MMM", Locale.US).format(date);
        } catch (Exception error) {
            return key;
        }
    }

    // ----- Money and dates -----

    public static long parseCentsSafe(String text) {
        try {
            return parseCents(text);
        } catch (Exception error) {
            return 0;
        }
    }

    /** Exact cents from a decimal string with at most 2 places. Throws on anything else. */
    public static long parseCents(String text) {
        if (text == null) {
            throw new IllegalArgumentException("empty amount");
        }
        String clean = text.trim();
        if (clean.isEmpty()) {
            throw new IllegalArgumentException("empty amount");
        }
        BigDecimal value = new BigDecimal(clean);
        BigDecimal cents = value.movePointRight(2).setScale(0, RoundingMode.UNNECESSARY);
        return cents.longValueExact();
    }

    public static String money(long cents) {
        return BigDecimal.valueOf(cents, 2).toPlainString();
    }

    public static String formatMoney(long cents, String currency) {
        String code = currency == null || currency.trim().isEmpty() ? "USD" : currency.trim();
        String symbol = "USD".equalsIgnoreCase(code) ? "$" : code + " ";
        DecimalFormat format = new DecimalFormat("#,##0.00",
                DecimalFormatSymbols.getInstance(Locale.US));
        String body = format.format(BigDecimal.valueOf(Math.abs(cents), 2));
        return (cents < 0 ? "-" : "") + symbol + body;
    }

    public static boolean validDate(String text) {
        if (text == null || !text.matches("^\\d{4}-\\d{2}-\\d{2}$")) {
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

    public static String today() {
        return new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date());
    }

    public static String nowUtc() {
        SimpleDateFormat format = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
        format.setTimeZone(TimeZone.getTimeZone("UTC"));
        return format.format(new Date());
    }

    public static String nowLocal() {
        return new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).format(new Date());
    }

    public static String fileStamp() {
        return new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date());
    }
}
