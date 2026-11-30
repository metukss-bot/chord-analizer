package app.codedamgi

import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackParameters
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import chordengine.ChordSegment
import kotlinx.coroutines.delay
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlayerScreen(model: AppModel, item: Item, onBack: () -> Unit) {
    val context = LocalContext.current
    val analysis by model.analysis.collectAsState()
    val state = analysis[item.id]

    val player = remember(item.id) {
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.fromUri(Uri.parse(item.uri)))
            prepare()
        }
    }
    DisposableEffect(player) { onDispose { player.release() } }
    val view = LocalView.current
    DisposableEffect(Unit) {
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = false }
    }
    LaunchedEffect(item.id) { if (state == null) model.analyze(item) }

    var posMs by remember { mutableLongStateOf(0L) }
    var durMs by remember { mutableLongStateOf(item.durationSec * 1000L) }
    var playing by remember { mutableStateOf(false) }
    var seeking by remember { mutableStateOf<Float?>(null) }
    var transposeBy by rememberSaveable { mutableIntStateOf(0) }
    var speed by rememberSaveable { mutableFloatStateOf(1f) }
    LaunchedEffect(player) {
        while (true) {
            posMs = player.currentPosition
            if (player.duration > 0) durMs = player.duration
            playing = player.isPlaying
            delay(40)
        }
    }

    Scaffold(topBar = {
        TopAppBar(
            title = { Text(item.title, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 17.sp) },
            navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "뒤로") } },
        )
    }) { pad ->
        Column(Modifier.fillMaxSize().padding(pad)) {
            if (item.isVideo) {
                AndroidView(
                    factory = { PlayerView(it).apply { useController = false; this.player = player } },
                    modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(Color.Black),
                )
            }
            val t = posMs / 1000.0
            when (state) {
                is AnalysisState.Done -> ChordPanel(state.analysis.chords, state.analysis.key, t, transposeBy,
                    Modifier.weight(1f)) { player.seekTo((it * 1000).toLong()) }
                is AnalysisState.Running -> Column(Modifier.weight(1f).fillMaxWidth().padding(32.dp),
                    verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("코드 분석 중 ${(state.progress * 100).toInt()}%", fontSize = 18.sp)
                    Spacer(Modifier.height(12.dp))
                    LinearProgressIndicator(progress = { state.progress }, modifier = Modifier.fillMaxWidth())
                    Spacer(Modifier.height(8.dp))
                    Text("먼저 재생해도 돼요. 보통 30초 안에 끝나요.", color = Color.Gray, fontSize = 13.sp)
                }
                is AnalysisState.Failed -> Column(Modifier.weight(1f).fillMaxWidth().padding(32.dp),
                    verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("코드 분석에 실패했어요", fontSize = 18.sp)
                    Text(state.message, color = Color.Gray, fontSize = 13.sp, textAlign = TextAlign.Center)
                    Spacer(Modifier.height(12.dp))
                    Button(onClick = { model.analyze(item, force = true) }) { Text("다시 분석") }
                }
                null -> Spacer(Modifier.weight(1f))
            }

            // transpose + speed
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("키 이동", fontSize = 13.sp, color = Color.Gray)
                TextButton(onClick = { transposeBy -= 1 }) { Text("−", fontSize = 20.sp) }
                Text(if (transposeBy > 0) "+$transposeBy" else "$transposeBy", fontWeight = FontWeight.Bold,
                    modifier = Modifier.clickable { transposeBy = 0 })
                TextButton(onClick = { transposeBy += 1 }) { Text("+", fontSize = 20.sp) }
                Spacer(Modifier.weight(1f))
                listOf(0.5f, 0.75f, 1f).forEach { s ->
                    FilterChip(selected = speed == s, onClick = {
                        speed = s; player.playbackParameters = PlaybackParameters(s)
                    }, label = { Text(if (s == 1f) "1x" else "${s}x", fontSize = 12.sp) },
                        modifier = Modifier.padding(start = 4.dp))
                }
            }

            // seek bar + buttons
            val dur = durMs.coerceAtLeast(1L)
            Slider(
                value = seeking ?: (posMs.toFloat() / dur).coerceIn(0f, 1f),
                onValueChange = { seeking = it },
                onValueChangeFinished = { seeking?.let { player.seekTo((it * dur).toLong()) }; seeking = null },
                modifier = Modifier.padding(horizontal = 16.dp),
            )
            Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(formatDuration((posMs / 1000).toInt()), fontSize = 12.sp, color = Color.Gray)
                Text(formatDuration((durMs / 1000).toInt()), fontSize = 12.sp, color = Color.Gray)
            }
            Row(Modifier.fillMaxWidth().padding(bottom = 16.dp), horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically) {
                OutlinedButton(onClick = { player.seekTo((player.currentPosition - 5000).coerceAtLeast(0)) }) { Text("◀◀ 5초") }
                Spacer(Modifier.width(16.dp))
                FilledIconButton(onClick = { if (player.isPlaying) player.pause() else player.play() },
                    modifier = Modifier.height(64.dp).width(64.dp)) {
                    Text(if (playing) "❚❚" else "▶", fontSize = 24.sp)
                }
                Spacer(Modifier.width(16.dp))
                OutlinedButton(onClick = { player.seekTo(player.currentPosition + 5000) }) { Text("5초 ▶▶") }
            }
        }
    }
}

private fun indexAt(chords: List<ChordSegment>, t: Double): Int {
    var lo = 0; var hi = chords.size - 1; var ans = 0
    while (lo <= hi) {
        val mid = (lo + hi) / 2
        if (chords[mid].start <= t) { ans = mid; lo = mid + 1 } else hi = mid - 1
    }
    return ans
}

@Composable
private fun ChordPanel(chords: List<ChordSegment>, key: String, t: Double, shift: Int, modifier: Modifier,
                       onSeek: (Double) -> Unit) {
    if (chords.isEmpty()) {
        Box(modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Text("코드를 찾지 못했어요") }
        return
    }
    val cur = indexAt(chords, t)
    val c = chords[cur]
    val next = chords.getOrNull(cur + 1)
    Column(modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.Bottom) {
            Column(Modifier.weight(1f)) {
                Text("지금", fontSize = 12.sp, color = Color.Gray)
                Text(displayChord(transpose(c.chord, shift)), fontSize = 64.sp, fontWeight = FontWeight.Bold, color = Accent,
                    maxLines = 1)
            }
            Column(horizontalAlignment = Alignment.End) {
                Text("다음", fontSize = 12.sp, color = Color.Gray)
                Text(next?.let { displayChord(transpose(it.chord, shift)) } ?: "끝", fontSize = 32.sp,
                    fontWeight = FontWeight.SemiBold, color = Color.DarkGray, maxLines = 1)
            }
        }
        val frac = ((t - c.start) / (c.end - c.start).coerceAtLeast(0.01)).toFloat().coerceIn(0f, 1f)
        LinearProgressIndicator(progress = { frac }, modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp))
        Text("키 ${transpose(key.removeSuffix("m"), shift)}${if (key.endsWith("m")) "m" else ""}",
            fontSize = 12.sp, color = Color.Gray, modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp))

        ChordLane(chords, t, cur, shift, onSeek)

        val grid = rememberLazyGridState()
        LaunchedEffect(cur) {
            val visible = grid.layoutInfo.visibleItemsInfo
            if (visible.isEmpty() || cur < visible.first().index || cur > visible.last().index - 2)
                grid.animateScrollToItem(maxOf(0, cur - 4))
        }
        LazyVerticalGrid(
            columns = GridCells.Adaptive(76.dp), state = grid,
            modifier = Modifier.fillMaxWidth().weight(1f).padding(horizontal = 12.dp),
        ) {
            itemsIndexed(chords) { i, seg ->
                val active = i == cur
                Column(
                    Modifier.padding(3.dp)
                        .background(if (active) Accent else Color(0xFFF1F3F8), RoundedCornerShape(10.dp))
                        .border(1.dp, if (active) Accent else Color(0xFFE0E3EA), RoundedCornerShape(10.dp))
                        .clickable { onSeek(seg.start) }
                        .padding(vertical = 8.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(displayChord(transpose(seg.chord, shift)), fontWeight = FontWeight.Bold, fontSize = 17.sp,
                        color = if (active) Color.White else Color.Black, maxLines = 1)
                    Text(formatDuration(seg.start.toInt()), fontSize = 10.sp,
                        color = if (active) Color(0xDDFFFFFF) else Color.Gray)
                }
            }
        }
    }
}

/**
 * Scrolling chord timeline (same idea as the Windows app): each block is as wide as the chord
 * lasts, the red playhead sits at 25% of the width and the blocks slide left while playing.
 * Tap a block to jump there.
 */
@Composable
private fun ChordLane(chords: List<ChordSegment>, t: Double, cur: Int, shift: Int, onSeek: (Double) -> Unit) {
    val measurer = rememberTextMeasurer()
    val pps = 70.dp            // width of one second
    val label = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Bold)
    val currentT by androidx.compose.runtime.rememberUpdatedState(t)
    Canvas(
        Modifier.fillMaxWidth().height(64.dp).padding(horizontal = 12.dp, vertical = 4.dp)
            .background(Color.White, RoundedCornerShape(10.dp))
            .border(1.dp, Color(0xFFE0E3EA), RoundedCornerShape(10.dp))
            .pointerInput(chords) {
                detectTapGestures { pos ->
                    val x0 = size.width * 0.25f
                    onSeek((currentT + (pos.x - x0) / pps.toPx()).coerceAtLeast(0.0))
                }
            },
    ) {
        val w = size.width
        val h = size.height
        val px = pps.toPx()
        val x0 = w * 0.25f
        val tLeft = t - x0 / px
        val tRight = t + (w - x0) / px
        val top = 6.dp.toPx()
        val bh = h - 2 * top
        chords.forEachIndexed { k, c ->
            if (c.end < tLeft || c.start > tRight) return@forEachIndexed
            val xa = (x0 + (c.start - t) * px).toFloat()
            val xb = (x0 + (c.end - t) * px).toFloat()
            val active = k == cur
            val blank = c.chord == "N"
            val fill = when {
                active -> Accent
                blank -> Color(0xFFF1F2F6)
                k % 2 == 1 -> Color(0xFFEEF1FE)
                else -> Color(0xFFDFE4FB)
            }
            drawRoundRect(fill, Offset(xa + 1.5f, top), Size((xb - xa - 3f).coerceAtLeast(1f), bh),
                cornerRadius = CornerRadius(6.dp.toPx()))
            if (!blank && xb - xa > 26.dp.toPx()) {
                val text = measurer.measure(displayChord(transpose(c.chord, shift)),
                    label.copy(color = if (active) Color.White else Color(0xFF1C1F2A)))
                val pad = 8.dp.toPx()
                // keep the current chord's name readable while its block slides past the playhead
                val cx = if (xa < x0 && x0 < xb) maxOf(xa + pad, minOf(x0 + pad, xb - text.size.width - pad)) else xa + pad
                if (cx + text.size.width <= xb + 2f)
                    drawText(text, topLeft = Offset(cx, (h - text.size.height) / 2f))
            }
        }
        drawLine(Color(0xFFE53935), Offset(x0, 2f), Offset(x0, h - 2f), strokeWidth = 2.dp.toPx())
    }
}
