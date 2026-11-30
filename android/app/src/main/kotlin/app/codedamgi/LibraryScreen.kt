package app.codedamgi

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil.compose.AsyncImage

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LibraryScreen(model: AppModel, onOpen: (Item) -> Unit) {
    val context = LocalContext.current
    val items by model.items.collectAsState()
    val jobs by model.jobs.collectAsState()
    val analysis by model.analysis.collectAsState()
    val message by model.message.collectAsState()
    val snackbar = remember { SnackbarHostState() }
    var showSettings by remember { mutableStateOf(false) }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var confirmDelete by remember { mutableStateOf<Item?>(null) }

    LaunchedEffect(message) {
        message?.let { snackbar.showSnackbar(it); model.clearMessage() }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri?.let(model::importFile)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("코드담기", fontWeight = FontWeight.Bold) },
                actions = {
                    IconButton(onClick = { showSettings = true }) { Icon(Icons.Filled.Settings, "설정") }
                },
            )
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { pad ->
        val shown = when (tab) {
            1 -> items.filter { it.isVideo }
            2 -> items.filter { !it.isVideo }
            else -> items
        }
        LazyColumn(Modifier.fillMaxSize().padding(pad), contentPadding = PaddingValues(bottom = 24.dp)) {
            item { DownloadBar(model, onPickFile = { picker.launch(arrayOf("audio/*", "video/*")) }) }
            items(jobs, key = { "job" + it.id }) { JobRow(model, it) }
            item {
                TabRow(selectedTabIndex = tab, containerColor = Color.White) {
                    listOf("전체 ${items.size}", "동영상", "오디오").forEachIndexed { i, t ->
                        Tab(selected = tab == i, onClick = { tab = i }, text = { Text(t) })
                    }
                }
            }
            if (shown.isEmpty()) {
                item {
                    Text(
                        "아직 받은 노래가 없어요.\n\n" +
                            "• 유튜브 링크를 복사한 뒤 [링크 붙여넣기]를 누르거나\n" +
                            "• 유튜브 앱에서 공유 → 코드담기 를 누르면 바로 받아요.\n" +
                            "• 폰에 있는 노래는 [내 폰의 파일 열기]로 넣을 수 있어요.\n\n" +
                            "노래를 누르면 재생하면서 코드를 보여줍니다.",
                        Modifier.padding(24.dp), color = Color.Gray, lineHeight = 22.sp,
                    )
                }
            }
            items(shown, key = { it.id }) { item ->
                ItemRow(
                    item, analysis[item.id], onOpen = { onOpen(item) },
                    onAction = { action ->
                        when (action) {
                            "share" -> share(context, item)
                            "copy" -> copyLink(context, item).also { model.say("링크를 복사했어요") }
                            "browser" -> context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(item.sourceUrl)))
                            "redownload" -> model.download(item.sourceUrl, item.kind)
                            "reanalyze" -> model.analyze(item, force = true)
                            "delete" -> confirmDelete = item
                        }
                    },
                )
                HorizontalDivider(color = Color(0xFFEEEEEE))
            }
        }
    }

    confirmDelete?.let { item ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text("삭제") },
            text = { Text("\"${item.title}\"\n\n목록에서만 지울까요, 폰에 저장된 파일도 지울까요?") },
            confirmButton = {
                TextButton(onClick = { model.delete(item, deleteFile = true); confirmDelete = null }) { Text("파일도 지우기") }
            },
            dismissButton = {
                TextButton(onClick = { model.delete(item, deleteFile = false); confirmDelete = null }) { Text("목록에서만") }
            },
        )
    }
    if (showSettings) SettingsDialog(model) { showSettings = false }
}

@Composable
private fun DownloadBar(model: AppModel, onPickFile: () -> Unit) {
    val context = LocalContext.current
    var kind by remember { mutableStateOf(model.kind) }
    var res by remember { mutableStateOf(model.resolution) }
    var url by rememberSaveable { mutableStateOf("") }
    var resMenu by remember { mutableStateOf(false) }

    Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = RoundedCornerShape(16.dp),
        modifier = Modifier.padding(12.dp).fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SingleChoiceSegmentedButtonRow(Modifier.weight(1f)) {
                    listOf("audio" to "♪ 오디오 MP3", "video" to "▶ 영상 MP4").forEachIndexed { i, (k, label) ->
                        SegmentedButton(
                            selected = kind == k,
                            onClick = { kind = k; model.kind = k },
                            shape = SegmentedButtonDefaults.itemShape(i, 2),
                        ) { Text(label, maxLines = 1) }
                    }
                }
                if (kind == "video") {
                    Box {
                        TextButton(onClick = { resMenu = true }) { Text("$res ▾") }
                        DropdownMenu(expanded = resMenu, onDismissRequest = { resMenu = false }) {
                            Downloader.RESOLUTIONS.forEach { r ->
                                DropdownMenuItem(text = { Text(r) }, onClick = { res = r; model.resolution = r; resMenu = false })
                            }
                        }
                    }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = url, onValueChange = { url = it }, singleLine = true,
                    placeholder = { Text("유튜브 링크") }, modifier = Modifier.weight(1f),
                )
                Button(onClick = { model.download(url); url = "" }, enabled = url.isNotBlank()) { Text("받기") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    val text = (context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager)
                        .primaryClip?.getItemAt(0)?.coerceToText(context)?.toString()
                    if (text.isNullOrBlank()) model.say("복사한 링크가 없어요") else model.download(text)
                }, modifier = Modifier.weight(1f)) { Text("＋ 링크 붙여넣기") }
                OutlinedButton(onClick = onPickFile, modifier = Modifier.weight(1f)) {
                    Icon(Icons.Filled.Add, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text("내 폰의 파일 열기")
                }
            }
        }
    }
}

@Composable
private fun JobRow(model: AppModel, job: Job) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(job.url, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 14.sp)
                Text(
                    "${job.label} · " + (job.error ?: job.status), fontSize = 12.sp,
                    color = if (job.error != null) Color(0xFFD32F2F) else Color.Gray, maxLines = 2,
                )
            }
            if (job.error != null) IconButton(onClick = { model.retryJob(job) }) { Icon(Icons.Filled.Refresh, "다시") }
            IconButton(onClick = { model.cancelJob(job) }) { Icon(Icons.Filled.Close, "취소") }
        }
        if (job.error == null) LinearProgressIndicator(progress = { job.progress }, modifier = Modifier.fillMaxWidth())
    }
}

@Composable
private fun ItemRow(item: Item, state: AnalysisState?, onOpen: () -> Unit, onAction: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(width = 112.dp, height = 63.dp).clip(RoundedCornerShape(8.dp)).background(Color(0xFFE3E6EE))) {
            if (item.thumbnail.isNotEmpty()) {
                AsyncImage(model = item.thumbnail, contentDescription = null, contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize())
            } else {
                Text(if (item.isVideo) "▶" else "♪", Modifier.align(Alignment.Center), fontSize = 26.sp, color = Color.Gray)
            }
            if (item.durationSec > 0) {
                Text(
                    formatDuration(item.durationSec), color = Color.White, fontSize = 11.sp,
                    modifier = Modifier.align(Alignment.BottomEnd).padding(4.dp)
                        .background(Color(0xAA000000), RoundedCornerShape(4.dp)).padding(horizontal = 4.dp),
                )
            }
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(item.title, maxLines = 2, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.Medium, fontSize = 15.sp)
            val meta = listOf(item.channel, formatSize(item.sizeBytes), listOf(item.format, item.quality).filter { it.isNotEmpty() }.joinToString(" "))
                .filter { it.isNotEmpty() }.joinToString(" · ")
            Text(meta, fontSize = 12.sp, color = Color.Gray, maxLines = 1, overflow = TextOverflow.Ellipsis)
            when (state) {
                is AnalysisState.Running -> Text("코드 분석 중 ${(state.progress * 100).toInt()}%", fontSize = 12.sp, color = Accent)
                is AnalysisState.Done -> Text("키 ${state.analysis.key} · 코드 ${state.analysis.chords.count { it.chord != "N" }}개",
                    fontSize = 12.sp, color = Color(0xFF00897B))
                is AnalysisState.Failed -> Text("분석 실패", fontSize = 12.sp, color = Color(0xFFD32F2F))
                null -> {}
            }
        }
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, "메뉴") }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                val entries = buildList {
                    add("share" to "공유 / 다른 앱으로 보내기")
                    if (item.sourceUrl.isNotEmpty()) {
                        add("copy" to "링크 주소 복사"); add("browser" to "유튜브에서 열기"); add("redownload" to "다시 받기")
                    }
                    add("reanalyze" to "코드 다시 분석")
                    add("delete" to "삭제")
                }
                entries.forEach { (a, label) ->
                    DropdownMenuItem(text = { Text(label) }, onClick = { menu = false; onAction(a) })
                }
            }
        }
    }
}

@Composable
private fun SettingsDialog(model: AppModel, onDismiss: () -> Unit) {
    var q by remember { mutableStateOf(model.mp3Kbps) }
    var auto by remember { mutableStateOf(model.autoAnalyze) }
    val version = remember { model.downloaderVersion() }
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = onDismiss) { Text("닫기") } },
        title = { Text("설정") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("MP3 음질", fontWeight = FontWeight.Bold)
                Downloader.MP3_QUALITIES.forEach { v ->
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { q = v; model.mp3Kbps = v }) {
                        RadioButton(selected = q == v, onClick = { q = v; model.mp3Kbps = v }); Text("${v}kbps")
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("받은 뒤 바로 코드 분석", Modifier.weight(1f))
                    Switch(checked = auto, onCheckedChange = { auto = it; model.autoAnalyze = it })
                }
                Spacer(Modifier.height(4.dp))
                Text("저장 위치: 다운로드/${Downloader.FOLDER} 폴더", fontSize = 13.sp, color = Color.Gray)
                Text("다운로더(yt-dlp) 버전: $version", fontSize = 13.sp, color = Color.Gray)
                OutlinedButton(onClick = { model.updateDownloader() }) { Text("다운로더 업데이트") }
                Text("갑자기 안 받아지면 대부분 유튜브 쪽 변경 때문이에요. 업데이트를 눌러 보세요.", fontSize = 12.sp, color = Color.Gray)
            }
        },
    )
}

private fun share(context: Context, item: Item) {
    val send = Intent(Intent.ACTION_SEND).apply {
        type = if (item.isVideo) "video/*" else "audio/*"
        putExtra(Intent.EXTRA_STREAM, Uri.parse(item.uri))
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    context.startActivity(Intent.createChooser(send, item.title))
}

private fun copyLink(context: Context, item: Item) {
    (context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager)
        .setPrimaryClip(ClipData.newPlainText("link", item.sourceUrl))
}
