package app.tubedamgi

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Thin wrapper around yt-dlp (youtubedl-android): download, then move into Download/튜브담기. */
object Downloader {
    const val FOLDER = "튜브담기"
    val RESOLUTIONS = listOf("최고 화질", "2160p", "1440p", "1080p", "720p", "480p", "360p")
    val MP3_QUALITIES = listOf("320", "192", "128")

    @Volatile private var ready = false

    @Synchronized
    fun init(context: Context) {
        if (ready) return
        YoutubeDL.getInstance().init(context)
        FFmpeg.getInstance().init(context)
        ready = true
    }

    /** Updates yt-dlp itself (YouTube changes often). Returns a short status text. */
    fun update(context: Context): String {
        init(context)
        val status = YoutubeDL.getInstance().updateYoutubeDL(context, YoutubeDL.UpdateChannel.STABLE)
        val v = YoutubeDL.getInstance().versionName(context) ?: YoutubeDL.getInstance().version(context) ?: "?"
        return when (status) {
            YoutubeDL.UpdateStatus.DONE -> "다운로더를 새 버전($v)으로 업데이트했어요"
            else -> "다운로더가 최신 버전이에요 ($v)"
        }
    }

    fun version(context: Context): String =
        YoutubeDL.getInstance().versionName(context) ?: YoutubeDL.getInstance().version(context) ?: "?"

    fun cancel(jobId: String) {
        try { YoutubeDL.getInstance().destroyProcessById(jobId) } catch (_: Exception) {}
    }

    /**
     * Blocking. kind "audio" -> MP3 at mp3Kbps, "video" -> MP4 up to resolution.
     * onProgress(percent 0..100, status line).
     */
    fun download(
        context: Context, jobId: String, url: String, kind: String, resolution: String, mp3Kbps: String,
        onProgress: (Float, String) -> Unit,
    ): Item {
        init(context)
        val dir = File(context.cacheDir, "dl/$jobId").apply { deleteRecursively(); mkdirs() }
        try {
            val req = YoutubeDLRequest(url)
            req.addOption("--no-playlist")
            req.addOption("--no-mtime")
            req.addOption("--write-info-json")
            req.addOption("-o", dir.absolutePath + "/%(id)s.%(ext)s")
            if (kind == "audio") {
                req.addOption("-f", "ba/b")
                req.addOption("-x")
                req.addOption("--audio-format", "mp3")
                req.addOption("--audio-quality", "${mp3Kbps}K")
            } else {
                val h = resolution.removeSuffix("p").toIntOrNull()
                req.addOption("-f", if (h != null) "bv*[height<=$h]+ba/b[height<=$h]/bv*+ba/b" else "bv*+ba/b")
                req.addOption("-S", "res,vcodec:h264,acodec:aac")
                req.addOption("--merge-output-format", "mp4")
            }
            YoutubeDL.getInstance().execute(req, jobId) { progress, _, line ->
                onProgress(progress, line)
            }
            onProgress(100f, "저장하는 중")

            val info = dir.listFiles { f -> f.name.endsWith(".info.json") }?.firstOrNull()
                ?.let { JSONObject(it.readText()) } ?: JSONObject()
            val media = dir.listFiles()!!
                .filter { f -> f.isFile && f.extension.lowercase() !in setOf("json", "part", "webp", "jpg", "png", "ytdl", "temp") }
                .maxByOrNull { it.length() } ?: error("받은 파일을 찾지 못했어요")
            val title = info.optString("title").ifBlank { media.nameWithoutExtension }
            val ext = media.extension.lowercase()
            val mime = when (ext) {
                "mp3" -> "audio/mpeg"; "m4a" -> "audio/mp4"; "webm" -> if (kind == "audio") "audio/webm" else "video/webm"
                "mkv" -> "video/x-matroska"; else -> if (kind == "audio") "audio/*" else "video/mp4"
            }
            val size = media.length()
            val uri = saveToDownloads(context, media, safeName(title) + "." + ext, mime)
            val height = info.optInt("height", 0)
            return Item(
                id = UUID.randomUUID().toString(),
                title = title,
                uri = uri.toString(),
                kind = kind,
                format = ext.uppercase(),
                quality = if (kind == "audio") "${mp3Kbps}kbps" else if (height > 0) "${height}p" else "",
                sizeBytes = size,
                durationSec = info.optDouble("duration", 0.0).toInt(),
                channel = info.optString("uploader").ifBlank { info.optString("channel") },
                thumbnail = info.optString("thumbnail"),
                sourceUrl = info.optString("webpage_url").ifBlank { url },
            )
        } finally {
            dir.deleteRecursively()
        }
    }

    private fun safeName(s: String) = s.replace(Regex("[\\\\/:*?\"<>|\\n\\r\\t]"), " ").trim().take(120).ifBlank { "download" }

    private fun saveToDownloads(context: Context, file: File, name: String, mime: String): Uri {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + FOLDER)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: error("다운로드 폴더에 저장하지 못했어요")
        try {
            resolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        values.clear()
        values.put(MediaStore.MediaColumns.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        return uri
    }

    /** Pulls the first http(s) link out of shared text ("제목 https://youtu.be/..."). */
    fun extractUrl(text: String): String? = Regex("https?://\\S+").find(text)?.value?.trimEnd(')', ']', '"', '\'')
}
