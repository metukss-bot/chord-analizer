package app.codedamgi

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** One song or video in the list (downloaded from YouTube, or a file opened from the phone). */
data class Item(
    val id: String,
    val title: String,
    val uri: String,              // content:// Uri of the media file
    val kind: String,             // "audio" or "video"
    val format: String,           // "MP3", "MP4"...
    val quality: String,          // "320kbps", "1080p", ""
    val sizeBytes: Long,
    val durationSec: Int,
    val channel: String = "",
    val thumbnail: String = "",   // http(s) URL or ""
    val sourceUrl: String = "",   // YouTube link, "" for local files
    val addedAt: Long = System.currentTimeMillis(),
) {
    val isVideo get() = kind == "video"

    fun toJson() = JSONObject().apply {
        put("id", id); put("title", title); put("uri", uri); put("kind", kind); put("format", format)
        put("quality", quality); put("sizeBytes", sizeBytes); put("durationSec", durationSec)
        put("channel", channel); put("thumbnail", thumbnail); put("sourceUrl", sourceUrl); put("addedAt", addedAt)
    }

    companion object {
        fun fromJson(o: JSONObject) = Item(
            id = o.getString("id"), title = o.optString("title"), uri = o.getString("uri"),
            kind = o.optString("kind", "audio"), format = o.optString("format"), quality = o.optString("quality"),
            sizeBytes = o.optLong("sizeBytes"), durationSec = o.optInt("durationSec"),
            channel = o.optString("channel"), thumbnail = o.optString("thumbnail"),
            sourceUrl = o.optString("sourceUrl"), addedAt = o.optLong("addedAt"),
        )
    }
}

/** The list is a small JSON file in the app's private storage. */
class LibraryStore(context: Context) {
    private val file = File(context.filesDir, "library.json")
    private val analysisDir = File(context.filesDir, "analysis").apply { mkdirs() }

    fun load(): List<Item> = try {
        val arr = JSONArray(file.readText())
        (0 until arr.length()).map { Item.fromJson(arr.getJSONObject(it)) }
    } catch (e: Exception) {
        emptyList()
    }

    fun save(items: List<Item>) {
        val arr = JSONArray()
        items.forEach { arr.put(it.toJson()) }
        val tmp = File(file.path + ".tmp")
        tmp.writeText(arr.toString())
        tmp.renameTo(file)
    }

    fun analysisFile(id: String) = File(analysisDir, "$id.json")
}

fun formatDuration(sec: Int): String =
    if (sec >= 3600) "%d:%02d:%02d".format(sec / 3600, sec / 60 % 60, sec % 60) else "%d:%02d".format(sec / 60, sec % 60)

fun formatSize(bytes: Long): String = when {
    bytes <= 0 -> ""
    bytes >= 1L shl 30 -> "%.1fGB".format(bytes / (1L shl 30).toDouble())
    bytes >= 1L shl 20 -> "%.1fMB".format(bytes / (1L shl 20).toDouble())
    else -> "%dKB".format(bytes / 1024)
}
