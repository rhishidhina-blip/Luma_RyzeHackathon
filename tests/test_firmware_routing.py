"""Execute the current sketch's mixer in a host harness; this is not a board/driver test."""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import unittest


class FirmwareRoutingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('g++'), 'Host C++ compiler unavailable')
    def test_actual_mixer_keeps_private_channels_separate_during_replay(self):
        sketch = Path('firmware/LumaESP32/LumaESP32.ino').read_text()
        mixer = sketch[sketch.index('static void mixPlayback(void *) {'):sketch.index('static void updateLeds(')]
        prefix = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <deque>
#include <vector>
#include <cstdio>
static const int CHUNK_FRAMES=4, PLAYBACK_ATTENUATION=32, SPEAKER_ATTENUATION=4;
struct PlaybackChunk { uint32_t generation; size_t frames; bool final; uint8_t pcm[CHUNK_FRAMES*2]; };
static std::deque<PlaybackChunk> buffers[2];
static int playbackQueues[2]={0,1};
static std::atomic<uint32_t> playbackGeneration[2], finalWritten[2];
static std::atomic<bool> speakerMode{false}, groupIntent{true};
static std::vector<std::vector<int16_t>> writes;
struct Stop {};
static int targetWrites=1; static bool replay=false;
#define pdTRUE 1
#define ESP_OK 0
#define I2S_NUM_1 1
#define pdMS_TO_TICKS(x) (x)
static int xQueueReceive(int seat, PlaybackChunk* c,int) {
 if(buffers[seat].empty())return 0;*c=buffers[seat].front();buffers[seat].pop_front();return 1;
}
static uint16_t readLe16(const uint8_t*p){return p[0]|(p[1]<<8);}
static void delay(int){}
static PlaybackChunk chunk(int sample,uint32_t generation) {
 PlaybackChunk c={};c.generation=generation;c.frames=CHUNK_FRAMES;
 for(int i=0;i<CHUNK_FRAMES;i++){c.pcm[2*i]=sample&255;c.pcm[2*i+1]=(sample>>8)&255;}return c;
}
static int i2s_write(int,void* data,size_t n,size_t* written,int) {
 int16_t* words=(int16_t*)data;writes.emplace_back(words,words+n/2);*written=n;
 if(replay && writes.size()==1){playbackGeneration[0]=3;buffers[0].push_back(chunk(7776,1));buffers[0].push_back(chunk(3200,3));}
 if((int)writes.size()>=targetWrites)throw Stop();return ESP_OK;
}
'''
        suffix = r'''
static void run(bool speaker,bool restart,int a,int b) {
 for(int s=0;s<2;s++){buffers[s].clear();playbackGeneration[s]=1;finalWritten[s]=0;}
 writes.clear();speakerMode=speaker;replay=restart;targetWrites=restart?2:1;
 if(a)buffers[0].push_back(chunk(a,1));
 if(b){buffers[1].push_back(chunk(b,1));if(restart)buffers[1].push_back(chunk(b,1));}
 try{mixPlayback(nullptr);}catch(Stop&){}
 for(size_t frame=0;frame<CHUNK_FRAMES;frame++){
  assert(writes[0][2*frame]==a/(speaker?4:32));
  assert(writes[0][2*frame+1]==(speaker?a/4:b/32));
  if(restart){assert(writes[1][2*frame]==3200/32);assert(writes[1][2*frame+1]==b/32);}
 }
}
int main(){run(false,false,1600,0);run(false,false,0,-3200);run(false,false,1600,-3200);run(false,true,1600,-3200);run(true,false,1600,-3200);puts("A-only, B-only, simultaneous private, A replay with stale chunk, speaker routing passed");}
'''
        with TemporaryDirectory() as folder:
            source = Path(folder)/'routing.cpp';binary=Path(folder)/'routing'
            source.write_text(prefix+mixer+suffix)
            compiled=subprocess.run(['g++','-std=c++11',str(source),'-o',str(binary)],capture_output=True,text=True)
            self.assertEqual(compiled.returncode,0,compiled.stderr)
            result=subprocess.run([str(binary)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('speaker routing passed',result.stdout)
