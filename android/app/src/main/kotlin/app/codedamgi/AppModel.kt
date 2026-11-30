package app.codedamgi

import android.app.Application
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import chordengine.Analysis
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.util.UUID

data class Job(
    val id: String,
    val url: String,
    val kind: String,
    val label: String,
    val progress: Float = 0f,
    val status: String = "준비 중",
    val error: String? = null,
)

sealed class AnalysisState {
    data class Running(val progress: Float) : AnalysisState()
    data class Done(val analysis: Analysis) : AnalysisState()
    data class Failed(val message: String) : AnalysisState()
}

class AppModel(app: Application) : AndroidViewModel(app) {
    private val ctx: Context get() = getApplication()
    private val store = LibraryStore(app)
    private val prefs = app.getSharedPreferences("settings", Context.MODE_PRIVATE)

    private val _items = MutableStateFlow(store.load())
    val items: StateFlow<List<Item>> = _items

    private val _jobs = MutableStateFlow<List<Job>>(emptyList())
    val jobs: StateFlow<List<Job>> = _jobs

    private val _analysis = MutableStateFlow<Map<String, AnalysisState>>(emptyMap())
    val analysis: StateFlow<Map<String, AnalysisState>> = _analysis

    private val _message = MutableStateFlow<String?>(null)
    val message: StateFlow<String?> = _message

    var kind: String
        get() = prefs.getString("kind", "audio")!!
        set(v) = prefs.edit().putString("kind", v).apply()
    var resolution: String
        get() = prefs.getString("resolution", "1080p")!!
        set(v) = prefs.edit().putString("resolution", v).apply()
    var mp3Kbps: String
        get() = prefs.getString("mp3", "320")!!
        set(v) = prefs.edit().putString("mp3", v).apply()
    var autoAnalyze: Boolean
        get() = prefs.getBoolean("autoAnalyze", true)
        set(v) = prefs.edit().putBoolean("autoAnalyze", v).apply()

    private val queue = Mutex()            // one download at a time, like the PC version
    private val analysisLock = Mutex()     // one analysis at a time (memory)

    init {
        // Prepare yt-dlp and keep it fresh (once a day): YouTube breaks old versions.
        viewModelScope.launch(Dispatchers.IO) {
            try {
                Downloader.init(ctx)
                val last = prefs.getLong("ytdlpUpdated", 0)
                if (System.currentTimeMillis() - last > 24 * 3600_000L) {
                    Downloader.update(ctx)
                    prefs.edit().putLong("ytdlpUpdated", System.currentTimeMillis()).apply()
                }
            } catch (e: Exception) {
                // offline or GitHub unreachable: keep the bundled version
            }
        }
        // Show cached analyses right away.
        _analysis.value = _items.value.mapNotNull { item ->
            Analyzer.cached(store, item)?.let { item.id to AnalysisState.Done(it) }
        }.toMap()
    }

    fun clearMessage() { _message.value = null }
    fun say(text: String) { _message.value = text }

    fun download(url: String, kindOverride: String? = null) {
        val clean = Downloader.extractUrl(url) ?: url.trim()
        if (!clean.startsWith("http")) { say("유튜브 링크가 아니에요"); return }
        val k = kindOverride ?: kind
        val label = if (k == "audio") "MP3 ${mp3Kbps}kbps" else "MP4 $resolution"
        val job = Job(UUID.randomUUID().toString(), clean, k, label)
        val res = resolution; val q = mp3Kbps
        _jobs.update { it + job }
        viewModelScope.launch(Dispatchers.IO) {
            queue.withLock {
                if (_jobs.value.none { it.id == job.id }) return@withLock   // cancelled while waiting
                setJob(job.id) { it.copy(status = "받는 중") }
                try {
                    val item = Downloader.download(ctx, job.id, clean, k, res, q) { p, line ->
                        setJob(job.id) { it.copy(progress = p.coerceIn(0f, 100f) / 100f, status = shortStatus(line)) }
                    }
                    _items.update { listOf(item) + it }
                    store.save(_items.value)
                    _jobs.update { list -> list.filterNot { it.id == job.id } }
                    if (autoAnalyze) analyze(item)
                } catch (e: Throwable) {
                    if (_jobs.value.none { it.id == job.id }) return@withLock   // cancelled
                    setJob(job.id) { it.copy(error = friendlyError(e)) }
                }
            }
        }
    }

    fun cancelJob(job: Job) {
        _jobs.update { list -> list.filterNot { it.id == job.id } }
        Downloader.cancel(job.id)
    }

    fun retryJob(job: Job) {
        _jobs.update { list -> list.filterNot { it.id == job.id } }
        download(job.url, job.kind)
    }

    private fun setJob(id: String, f: (Job) -> Job) = _jobs.update { list -> list.map { if (it.id == id) f(it) else it } }

    private fun shortStatus(line: String): String {
        val l = line.trim()
        return when {
            l.contains("[ExtractAudio]") -> "MP3로 바꾸는 중"
            l.contains("[Merger]") -> "영상과 소리를 합치는 중"
            l.startsWith("[download]") -> l.removePrefix("[download]").trim().take(60)
            else -> "받는 중"
        }
    }

    private fun friendlyError(e: Throwable): String {
        val m = e.message ?: e.toString()
        return when {
            "Unable to resolve host" in m || "network" in m.lowercase() -> "인터넷 연결을 확인해 주세요"
            "Sign in to confirm" in m || "bot" in m -> "유튜브가 잠시 막았어요. 설정에서 다운로더 업데이트 후 다시 해보세요"
            "Video unavailable" in m || "Private video" in m -> "볼 수 없는 영상이에요 (비공개/삭제)"
            "Unsupported URL" in m -> "지원하지 않는 링크예요"
            else -> m.lines().lastOrNull { it.contains("ERROR") }?.substringAfter("ERROR:")?.trim()?.take(160)
                ?: m.take(160)
        }
    }

    fun analyze(item: Item, force: Boolean = false) {
        val cur = _analysis.value[item.id]
        if (cur is AnalysisState.Running) return
        if (!force && cur is AnalysisState.Done) return
        _analysis.update { it + (item.id to AnalysisState.Running(0f)) }
        viewModelScope.launch(Dispatchers.Default) {
            analysisLock.withLock {
                try {
                    val res = Analyzer.analyze(ctx, store, item) { p ->
                        _analysis.update { it + (item.id to AnalysisState.Running(p)) }
                    }
                    _analysis.update { it + (item.id to AnalysisState.Done(res)) }
                } catch (e: Throwable) {
                    _analysis.update { it + (item.id to AnalysisState.Failed(e.message ?: e.toString())) }
                }
            }
        }
    }

    fun delete(item: Item, deleteFile: Boolean) {
        viewModelScope.launch(Dispatchers.IO) {
            if (deleteFile && item.sourceUrl.isNotEmpty()) {
                try {
                    ctx.contentResolver.delete(Uri.parse(item.uri), null, null)
                } catch (e: Exception) {
                    say("파일은 지우지 못했어요 (다운로드/${Downloader.FOLDER} 폴더에서 직접 지워 주세요)")
                }
            }
            store.analysisFile(item.id).delete()
            _items.update { list -> list.filterNot { it.id == item.id } }
            _analysis.update { it - item.id }
            store.save(_items.value)
        }
    }

    /** A song or video picked from the phone (or shared to the app). */
    fun importFile(uri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            try {
                try {
                    ctx.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
                } catch (_: SecurityException) { /* shared, not picked: readable for now */ }
                var name = "파일"
                var size = 0L
                ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
                    if (c.moveToFirst()) {
                        val ni = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        val si = c.getColumnIndex(OpenableColumns.SIZE)
                        if (ni >= 0) name = c.getString(ni) ?: name
                        if (si >= 0) size = c.getLong(si)
                    }
                }
                val mime = ctx.contentResolver.getType(uri) ?: ""
                val ext = name.substringAfterLast('.', "").uppercase()
                val dur = try {
                    android.media.MediaMetadataRetriever().run {
                        setDataSource(ctx, uri)
                        val d = extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLong() ?: 0L
                        release(); (d / 1000).toInt()
                    }
                } catch (_: Exception) { 0 }
                val item = Item(
                    id = UUID.randomUUID().toString(), title = name.substringBeforeLast('.'), uri = uri.toString(),
                    kind = if (mime.startsWith("video")) "video" else "audio", format = ext, quality = "",
                    sizeBytes = size, durationSec = dur,
                )
                _items.update { listOf(item) + it }
                store.save(_items.value)
                withContext(Dispatchers.Main) { analyze(item) }
            } catch (e: Exception) {
                say("파일을 열지 못했어요: ${e.message}")
            }
        }
    }

    fun updateDownloader() {
        viewModelScope.launch(Dispatchers.IO) {
            say("다운로더 업데이트 확인 중…")
            say(try {
                Downloader.update(ctx).also { prefs.edit().putLong("ytdlpUpdated", System.currentTimeMillis()).apply() }
            } catch (e: Exception) {
                "업데이트 실패: 인터넷 연결을 확인해 주세요"
            })
        }
    }

    fun downloaderVersion(): String = try { Downloader.version(ctx) } catch (_: Exception) { "?" }
}
