package com.aera.app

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
}
