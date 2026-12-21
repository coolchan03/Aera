package com.aera.app

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** One company entry from GET /api/companies. */
data class CompanyInfo(val path: String, val name: String)

/** One saved posting from GET /api/postings. */
data class PostingInfo(val date: String, val description: String, val splits: String, val nativeId: String)

/** One fixed asset from GET /api/assets. */
data class AssetInfo(val id: String, val description: String, val acquired: String, val cost: String)

/** One loan from GET /api/loans. */
data class LoanInfo(val id: String, val name: String, val principal: String, val rate: String, val periods: String)

data class UserInfo(val username: String, val role: String, val active: Boolean)

/** One customer or vendor from GET /api/parties. */
data class PartyInfo(val id: String, val kind: String, val name: String)

/** One invoice or bill from GET /api/documents. */
data class DocumentInfo(val id: String, val kind: String, val partyId: String, val total: String,
                        val balance: String, val postedOn: String)

/** One attachment saved in the company file from GET /api/attachments. */
data class AttachmentInfo(val id: String, val transactionId: String, val fileName: String, val size: Int, val sha256: String)

/** One caller-supplied benchmark from GET /api/benchmarks. */
data class BenchmarkInfo(val metric: String, val value: String, val unit: String, val source: String, val asOf: String)

/** One saved pay run from GET /api/payroll/runs. */
data class PayRunInfo(val runId: String, val payDate: String, val status: String, val approver: String, val journalStatus: String)

/** One payroll account role from GET /api/payroll/roles. */
data class PayrollRoleInfo(val key: String, val label: String, val status: String, val accountName: String)

/** One saved bank-feed line from GET /api/banking. */
data class BankLineInfo(val providerId: String, val date: String, val description: String, val amount: String, val status: String)

/** Saved bank-feed lines and the reconciliation warning. */
data class BankState(val bankAccountId: String, val lines: List<BankLineInfo>, val watchText: String)

class ApiClient(var server: String) {
    var token: String? = null
    var signedInPath: String? = null
    var username: String? = null
    var role: String? = null

    private fun encode(value: String) = URLEncoder.encode(value, "UTF-8")

    private fun request(method: String, route: String, body: JSONObject? = null): JSONObject {
        val connection = URL("$server$route").openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.connectTimeout = 15_000
        connection.readTimeout = 30_000
        connection.setRequestProperty("Content-Type", "application/json")
        token?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
        if (body != null) {
            connection.doOutput = true
            connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        }
        val stream = if (connection.responseCode in 200..299) connection.inputStream else connection.errorStream
        val text = stream?.bufferedReader()?.use(BufferedReader::readText).orEmpty()
        val parsed = if (text.startsWith("{")) JSONObject(text) else JSONObject()
        if (connection.responseCode !in 200..299) {
            throw IllegalStateException(parsed.optString("error", "Request failed (${connection.responseCode})"))
        }
        return parsed
    }

    private fun requestArray(route: String): JSONArray {
        val connection = URL("$server$route").openConnection() as HttpURLConnection
        connection.requestMethod = "GET"
        connection.setRequestProperty("Authorization", "Bearer ${token.orEmpty()}")
        val stream = if (connection.responseCode in 200..299) connection.inputStream else connection.errorStream
        val text = stream?.bufferedReader()?.use(BufferedReader::readText).orEmpty()
        if (connection.responseCode !in 200..299) {
            val message = if (text.startsWith("{")) JSONObject(text).optString("error", "Request failed") else "Request failed"
            throw IllegalStateException(message)
        }
        return JSONArray(text)
    }

    fun companies(folder: String): List<CompanyInfo> {
        val array = requestArray("/api/companies?dir=${encode(folder)}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            val name = obj.optJSONObject("metadata")?.optString("name") ?: obj.optString("path")
            CompanyInfo(obj.optString("path"), name)
        }
    }

    fun login(path: String, username: String, password: String) {
        val response = request("POST", "/api/login", JSONObject()
            .put("path", path).put("username", username).put("password", password))
        token = response.getString("token")
        signedInPath = path
        this.username = username
        role = response.optJSONObject("user")?.optString("role") ?: "user"
    }

    fun setup(path: String, username: String, password: String) {
        request("POST", "/api/setup", JSONObject()
            .put("path", path).put("username", username).put("password", password))
    }

    fun logout() {
        try { request("POST", "/api/logout", JSONObject()) } catch (_: Exception) { }
        token = null; signedInPath = null; username = null; role = null
    }

    fun dashboard(): String = request("GET", "/api/dashboard?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun accounts(): Pair<Map<String, String>, Map<String, String>> {
        val data = request("GET", "/api/accounts?path=${encode(signedInPath.orEmpty())}")
        val names = data.optJSONObject("names") ?: JSONObject()
        val types = data.optJSONObject("types") ?: JSONObject()
        return names.keys().asSequence().associateWith { names.optString(it) } to
            types.keys().asSequence().associateWith { types.optString(it) }
    }

    fun postings(): List<PostingInfo> {
        val array = request("GET", "/api/postings?path=${encode(signedInPath.orEmpty())}").optJSONArray("postings") ?: JSONArray()
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            PostingInfo(obj.optString("posted_on"), obj.optString("description"),
                obj.optJSONArray("splits")?.toString() ?: "", obj.optString("native_transaction_id"))
        }
    }

    fun postJournal(date: String, description: String, debitAccount: String, debitAmount: String,
                    creditAccount: String, creditAmount: String) {
        val splits = JSONArray()
            .put(JSONObject().put("account_id", debitAccount).put("value", debitAmount))
            .put(JSONObject().put("account_id", creditAccount).put("value", "-$creditAmount"))
        request("POST", "/api/postings", JSONObject().put("path", signedInPath)
            .put("posted_on", date).put("description", description).put("splits", splits))
    }

    fun report(kind: String, start: String, end: String): String =
        request("GET", "/api/reports?path=${encode(signedInPath.orEmpty())}&kind=${encode(kind)}&start=${encode(start)}&end=${encode(end)}").toString(2)

    fun assets(): List<AssetInfo> {
        val array = requestArray("/api/assets?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            AssetInfo(obj.optString("asset_id"), obj.optString("description"),
                obj.optString("acquisition_date"), obj.optString("cost"))
        }
    }

    fun saveAsset(id: String, description: String, acquired: String, cost: String, reason: String) {
        request("POST", "/api/assets", JSONObject().put("path", signedInPath)
            .put("asset_id", id).put("description", description).put("acquisition_date", acquired)
            .put("placed_in_service", acquired).put("cost", cost).put("depreciable", true)
            .put("depreciable_reason", reason).put("business_use_pct", "100"))
    }

    fun deleteAsset(id: String) {
        request("POST", "/api/assets/delete", JSONObject().put("path", signedInPath).put("asset_id", id))
    }

    fun loans(): List<LoanInfo> {
        val array = requestArray("/api/loans?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            LoanInfo(obj.optString("loan_id"), obj.optString("name"), obj.optString("principal"),
                obj.optString("annual_rate"), obj.optString("periods"))
        }
    }

    fun saveLoan(id: String, name: String, principal: String, rate: String, periods: Int) {
        request("POST", "/api/loans", JSONObject().put("path", signedInPath).put("loan_id", id)
            .put("name", name).put("principal", principal).put("annual_rate", rate).put("periods", periods))
    }

    fun deleteLoan(id: String) {
        request("POST", "/api/loans/delete", JSONObject().put("path", signedInPath).put("loan_id", id))
    }

    fun taxora(): String = request("GET", "/api/taxora?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun users(): List<UserInfo> {
        val array = requestArray("/api/users?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            UserInfo(obj.optString("username"), obj.optString("role"), obj.optBoolean("active", true))
        }
    }

    fun addUser(username: String, password: String, role: String) {
        request("POST", "/api/users", JSONObject().put("path", signedInPath)
            .put("username", username).put("password", password).put("role", role))
    }

    fun parties(): List<PartyInfo> {
        val array = requestArray("/api/parties?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            PartyInfo(obj.optString("id"), obj.optString("kind"), obj.optString("name"))
        }
    }

    fun saveParty(kind: String, name: String, email: String) {
        request("POST", "/api/parties", JSONObject().put("path", signedInPath)
            .put("kind", kind).put("name", name).put("email", email))
    }

    fun documents(): List<DocumentInfo> {
        val array = requestArray("/api/documents?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            DocumentInfo(obj.optString("id"), obj.optString("kind"), obj.optString("party_id"),
                obj.optString("total"), obj.optString("balance"), obj.optString("posted_on"))
        }
    }

    fun createDocument(kind: String, partyId: String, amount: String, postedOn: String) {
        request("POST", "/api/documents", JSONObject().put("path", signedInPath).put("kind", kind)
            .put("party_id", partyId).put("amount", amount).put("posted_on", postedOn))
    }

    fun budgets(): String = requestArray("/api/budgets?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun attachments(): List<AttachmentInfo> {
        val array = requestArray("/api/attachments?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            AttachmentInfo(obj.optString("attachment_id"), obj.optString("transaction_id"),
                obj.optString("file_name"), obj.optInt("size"), obj.optString("sha256"))
        }
    }

    fun addAttachment(transactionId: String, fileName: String, content: ByteArray) {
        val encoded = Base64.encodeToString(content, Base64.NO_WRAP)
        request("POST", "/api/attachments", JSONObject().put("path", signedInPath)
            .put("transaction_id", transactionId).put("file_name", fileName).put("data_b64", encoded))
    }

    fun deleteAttachment(id: String) {
        request("POST", "/api/attachments/delete", JSONObject().put("path", signedInPath).put("attachment_id", id))
    }

    fun benchmarkList(): List<BenchmarkInfo> {
        val array = requestArray("/api/benchmarks?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            BenchmarkInfo(obj.optString("metric"), obj.optString("value"), obj.optString("unit"),
                obj.optString("source"), obj.optString("as_of"))
        }
    }

    fun saveBenchmark(metric: String, value: String, unit: String, source: String, asOf: String, limits: String) {
        request("POST", "/api/benchmarks", JSONObject().put("path", signedInPath).put("metric", metric)
            .put("value", value).put("unit", unit).put("source", source).put("as_of", asOf).put("limits", limits))
    }

    fun backupSchedule(): JSONObject = request("GET", "/api/backup/schedule?path=${encode(signedInPath.orEmpty())}")

    fun saveBackupSchedule(externalFolder: String, keep: Int, intervalDays: Int) {
        request("POST", "/api/backup/schedule", JSONObject().put("path", signedInPath)
            .put("external_folder", externalFolder).put("keep", keep).put("interval_days", intervalDays))
    }

    fun runBackup(force: Boolean): String =
        request("POST", "/api/backup/run", JSONObject().put("path", signedInPath).put("force", force)).toString(2)

    fun backups(): String = requestArray("/api/backups?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun askAi(question: String, useLlm: Boolean = false): String =
        request("POST", "/api/ai/ask", JSONObject().put("path", signedInPath)
            .put("question", question).put("use_llm", useLlm)).toString(2)

    fun categorizeAi(lines: JSONArray, useLlm: Boolean = false): String =
        request("POST", "/api/ai/categorize", JSONObject().put("path", signedInPath)
            .put("lines", lines).put("use_llm", useLlm)).toString(2)

    fun tasks(): String = request("GET", "/api/tasks?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun reconciliation(): String = request("GET", "/api/reconciliation?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun createAccount(name: String, accountType: String, code: String, parentId: String, description: String) {
        request("POST", "/api/accounts", JSONObject().put("path", signedInPath).put("action", "create")
            .put("name", name).put("account_type", accountType).put("code", code)
            .put("parent_id", parentId).put("description", description))
    }

    fun payrollRuns(): List<PayRunInfo> {
        val array = requestArray("/api/payroll/runs?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            PayRunInfo(obj.optString("run_id"), obj.optString("pay_date"), obj.optString("status"),
                obj.optString("approver"), obj.optString("journal_status"))
        }
    }

    fun payrollRoles(): List<PayrollRoleInfo> {
        val array = requestArray("/api/payroll/roles?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            PayrollRoleInfo(obj.optString("key"), obj.optString("label"), obj.optString("status"),
                obj.optString("account_name"))
        }
    }

    fun approvePayRun(runId: String) {
        request("POST", "/api/payroll/approve", JSONObject().put("path", signedInPath).put("run_id", runId))
    }

    fun postPayRun(runId: String): String =
        request("POST", "/api/payroll/post", JSONObject().put("path", signedInPath).put("run_id", runId)).toString(2)

    fun createPayrollAccounts(): String =
        request("POST", "/api/payroll/accounts", JSONObject().put("path", signedInPath).put("action", "create")).toString(2)

    fun setPayrollAccount(key: String, accountId: String, reason: String) {
        request("POST", "/api/payroll/accounts", JSONObject().put("path", signedInPath)
            .put("action", "set").put("key", key).put("account_id", accountId).put("reason", reason))
    }

    fun clearPayrollAccount(key: String, reason: String) {
        request("POST", "/api/payroll/accounts", JSONObject().put("path", signedInPath)
            .put("action", "clear").put("key", key).put("reason", reason))
    }

    fun taxEstimate(year: Int, wages: String): String =
        request("GET", "/api/taxes/estimate?path=${encode(signedInPath.orEmpty())}&year=$year&wages=${encode(wages)}").toString(2)

    fun banking(): BankState {
        val data = request("GET", "/api/banking?path=${encode(signedInPath.orEmpty())}")
        val book = data.optJSONObject("book")
        val array = book?.optJSONArray("lines") ?: JSONArray()
        val lines = (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            BankLineInfo(obj.optString("provider_id"), obj.optString("date"), obj.optString("description"),
                obj.optString("amount"), obj.optString("status"))
        }
        val watch = data.optJSONObject("watch")
        return BankState(book?.optString("bank_account_id") ?: "", lines, watch?.toString() ?: "")
    }

    fun importBankStatement(bankAccountId: String, fileName: String, content: ByteArray, mapping: JSONObject? = null) {
        val body = JSONObject().put("path", signedInPath).put("bank_account_id", bankAccountId)
            .put("filename", fileName).put("data_b64", Base64.encodeToString(content, Base64.NO_WRAP))
        if (mapping != null) body.put("mapping", mapping)
        request("POST", "/api/banking/import", body)
    }

    fun bankCategorise(providerId: String, accountId: String) {
        request("POST", "/api/banking/categorise", JSONObject().put("path", signedInPath)
            .put("provider_id", providerId).put("account_id", accountId))
    }

    fun bankPost(providerId: String): String =
        request("POST", "/api/banking/post", JSONObject().put("path", signedInPath).put("provider_id", providerId)).toString(2)

    fun bankPreview(statementDate: String, beginning: String, ending: String): String =
        request("POST", "/api/banking/reconcile-preview", JSONObject().put("path", signedInPath)
            .put("statement_date", statementDate).put("beginning", beginning).put("ending", ending)).toString(2)

    fun bankConfirm(token: String): String =
        request("POST", "/api/banking/reconcile", JSONObject().put("path", signedInPath).put("token", token)).toString(2)

    fun budgetVariance(name: String): String =
        request("GET", "/api/budgets/variance?path=${encode(signedInPath.orEmpty())}&name=${encode(name)}").toString(2)

    fun backupsWithRoot(root: String): String =
        requestArray("/api/backups/list?path=${encode(signedInPath.orEmpty())}&root=${encode(root)}").toString(2)

    fun createBackup(root: String): String =
        request("POST", "/api/backup/create", JSONObject().put("path", signedInPath).put("root", root)).toString(2)

    fun setUserRole(username: String, role: String) {
        request("POST", "/api/users/role", JSONObject().put("path", signedInPath)
            .put("username", username).put("role", role))
    }

    fun setUserActive(username: String, active: Boolean) {
        request("POST", "/api/users/active", JSONObject().put("path", signedInPath)
            .put("username", username).put("active", active))
    }

    fun changeCompanyPassword(newPassword: String) {
        request("POST", "/api/company/password", JSONObject().put("path", signedInPath).put("new_password", newPassword))
    }

    fun company(): String = request("GET", "/api/company?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun me(): String = request("GET", "/api/me?path=${encode(signedInPath.orEmpty())}").toString(2)

    fun createDemo(dir: String): String =
        request("POST", "/api/demo", JSONObject().put("dir", dir)).toString(2)

    fun createCompany(dir: String, name: String, password: String): String =
        request("POST", "/api/companies/create", JSONObject().put("dir", dir).put("name", name).put("password", password)).toString(2)

    fun registerAccount(accountId: String, start: String, end: String, text: String): String =
        request("GET", "/api/register?path=${encode(signedInPath.orEmpty())}&account_id=${encode(accountId)}&start=${encode(start)}&end=${encode(end)}&text=${encode(text)}").toString(2)

    fun editAccount(accountId: String, name: String, accountType: String, code: String, parentId: String, description: String) {
        request("POST", "/api/accounts", JSONObject().put("path", signedInPath).put("action", "edit")
            .put("account_id", accountId).put("name", name).put("account_type", accountType)
            .put("code", code).put("parent_id", parentId).put("description", description))
    }

    fun deleteAccount(accountId: String) {
        request("POST", "/api/accounts", JSONObject().put("path", signedInPath)
            .put("action", "delete").put("account_id", accountId))
    }

    fun importChart(csvText: String): String =
        request("POST", "/api/accounts/import", JSONObject().put("path", signedInPath).put("csv_text", csvText)).toString(2)

    fun editPosting(commandId: String, description: String, postedOn: String, reason: String) {
        request("POST", "/api/postings/edit", JSONObject().put("path", signedInPath).put("command_id", commandId)
            .put("description", description).put("posted_on", postedOn).put("reason", reason))
    }

    fun deletePosting(commandId: String, transactionId: String, reason: String, overrideReconciled: Boolean) {
        request("POST", "/api/postings/delete", JSONObject().put("path", signedInPath).put("command_id", commandId)
            .put("transaction_id", transactionId).put("reason", reason).put("override_reconciled", overrideReconciled))
    }

    fun editParty(partyId: String, kind: String, name: String, email: String) {
        request("POST", "/api/parties", JSONObject().put("path", signedInPath).put("party_id", partyId)
            .put("kind", kind).put("name", name).put("email", email))
    }

    fun partyHistory(partyId: String): String =
        request("GET", "/api/parties/history?path=${encode(signedInPath.orEmpty())}&party_id=${encode(partyId)}").toString(2)

    fun recordPayment(docId: String, amount: String, postedOn: String): String =
        request("POST", "/api/documents/payment", JSONObject().put("path", signedInPath).put("doc_id", docId)
            .put("amount", amount).put("posted_on", postedOn)).toString(2)

    fun postPayment(docId: String, paymentId: String): String =
        request("POST", "/api/documents/post", JSONObject().put("path", signedInPath).put("action", "payment")
            .put("doc_id", docId).put("payment_id", paymentId)).toString(2)

    fun recordDeposit(partyId: String, gross: String, fee: String, postedOn: String): String =
        request("POST", "/api/documents/deposit", JSONObject().put("path", signedInPath).put("party_id", partyId)
            .put("gross", gross).put("merchant_fee", fee).put("posted_on", postedOn)).toString(2)

    fun postDeposit(depositId: String): String =
        request("POST", "/api/documents/post", JSONObject().put("path", signedInPath).put("action", "deposit")
            .put("deposit_id", depositId)).toString(2)

    fun depositCorrectionPreview(depositId: String): String =
        request("POST", "/api/documents/deposit-correction/preview", JSONObject().put("path", signedInPath)
            .put("deposit_id", depositId)).toString(2)

    fun correctDeposit(depositId: String, reason: String): String =
        request("POST", "/api/documents/deposit-correction", JSONObject().put("path", signedInPath)
            .put("deposit_id", depositId).put("reason", reason)).toString(2)

    fun saveBudget(name: String, reason: String, rows: JSONArray): String =
        request("POST", "/api/budgets", JSONObject().put("path", signedInPath).put("name", name)
            .put("reason", reason).put("rows", rows)).toString(2)

    fun backupList(root: String): String =
        request("GET", "/api/backups/list?path=${encode(signedInPath.orEmpty())}&root=${encode(root)}").toString(2)

    fun restoreBackup(folder: String, destination: String): String =
        request("POST", "/api/backup/restore", JSONObject().put("path", signedInPath)
            .put("folder", folder).put("destination", destination)).toString(2)

    fun bankSync(accessUrl: String, bankAccountId: String, since: String): String =
        request("POST", "/api/banking/sync", JSONObject().put("path", signedInPath)
            .put("access_url", accessUrl).put("bank_account_id", bankAccountId).put("since", since)).toString(2)

    fun bankMatch(providerId: String, commandId: String) {
        request("POST", "/api/banking/match", JSONObject().put("path", signedInPath)
            .put("provider_id", providerId).put("command_id", commandId))
    }

    fun reportAccounts(): List<Pair<String, String>> {
        val array = requestArray("/api/reports/accounts?path=${encode(signedInPath.orEmpty())}")
        return (0 until array.length()).map { index ->
            val obj = array.getJSONObject(index)
            obj.optString("account_id") to obj.optString("name")
        }
    }

    fun reportFor(kind: String, start: String, end: String, account: String): String {
        var route = "/api/reports?path=${encode(signedInPath.orEmpty())}&kind=${encode(kind)}&start=${encode(start)}&end=${encode(end)}"
        if (account.isNotBlank()) route += "&account=${encode(account)}"
        return request("GET", route).toString(2)
    }

    fun exportReport(kind: String, start: String, end: String, account: String, format: String): String {
        var route = "/api/reports/export?path=${encode(signedInPath.orEmpty())}&kind=${encode(kind)}&start=${encode(start)}&end=${encode(end)}&format=${encode(format)}"
        if (account.isNotBlank()) route += "&account=${encode(account)}"
        return request("GET", route).toString()
    }

    fun deleteBenchmark(metric: String, asOf: String) {
        request("POST", "/api/benchmarks/delete", JSONObject().put("path", signedInPath)
            .put("metric", metric).put("as_of", asOf))
    }
}
