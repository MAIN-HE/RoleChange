// Offline unit checks for private bridge invariants. This source and its
// executable are outside the runtime tree and excluded from distribution.
// Link against the official import library, exercise only test doubles here.
#include <xmax/xmax.h>
#include <cassert>
#include <cstdio>
#include <string>
#include <cstring>

namespace test {
std::string id[2];
int invalid=-1, pass, reads, destroyed, close_rc;
int up=1, down=1, up_calls, down_calls, bad, adaptive;
size_t device_count;
int released;
int32_t XMAX_CALL cameras(xmax_client, xmax_camera_list* list) {
    *list=reinterpret_cast<xmax_camera_list>(&device_count);
    return XMAX_OK;
}
size_t XMAX_CALL count(xmax_camera_list) {return device_count;}
int32_t XMAX_CALL device(xmax_camera_list, size_t i, xmax_camera_info* info) {
    assert(info->struct_size==sizeof(*info) && i<device_count);
    info->name=i==0 ? "Other" : "Selected";
    info->id=i==0 ? "unrelated-id" : (i==1 ? "chosen-id" : "duplicate-id");
    return XMAX_OK;
}
void XMAX_CALL release(xmax_camera_list) {++released;}
int32_t XMAX_CALL get_state(xmax_realtime, xmax_event* ev) {
    ++reads;
    assert(!destroyed && pass<2);
    if (pass==invalid) return XMAX_INVALID_STATE;
    std::memcpy(ev->session_id, id[pass].data(), id[pass].size());
    return XMAX_OK;
}
int32_t XMAX_CALL close(xmax_realtime) {pass=1; return close_rc;}
void XMAX_CALL destroy(xmax_realtime) {destroyed=1;}
int32_t XMAX_CALL set_up(xmax_realtime, int32_t n) {++up_calls; up=n; return bad==1? XMAX_RTC_ERROR:XMAX_OK;}
int32_t XMAX_CALL set_down(xmax_realtime, int32_t n) {++down_calls; down=n; return bad==2? XMAX_RTC_ERROR:XMAX_OK;}
int32_t XMAX_CALL get_quality(xmax_realtime, xmax_quality_status* s) {
    s->adaptive_enabled=adaptive;
    s->uplink_level=up;
    s->downlink_level=bad==3 ? 0:down;
    return bad==4 ? XMAX_INVALID_STATE:XMAX_OK;
}
int32_t XMAX_CALL cancel_now(void*) {return 1;}
int32_t XMAX_CALL allow(void*) {return 0;}
}
#define xmax_realtime_get_state test::get_state
#define xmax_realtime_close test::close
#define xmax_realtime_destroy test::destroy
#define xmax_realtime_set_uplink_quality_level test::set_up
#define xmax_realtime_set_downlink_quality_level test::set_down
#define xmax_realtime_get_quality test::get_quality
#define xmax_client_list_cameras test::cameras
#define xmax_camera_list_count test::count
#define xmax_camera_list_get test::device
#define xmax_camera_list_release test::release
#include "../bridge.cpp"

static void mount(std::string a, std::string b, int fail=-1, bool generation=true, int close_error=0) {
    test::id[0]=a; test::id[1]=b;
    test::pass=0; test::destroyed=0; test::reads=0;
    test::invalid=fail; test::close_rc=close_error;
    session.generation_requested=generation;
    session.realtime=reinterpret_cast<xmax_realtime>(&test::pass);
}
static void finish(std::string expected, int status=1) {
    assert(rcxmax_close()==status);
    assert(test::destroyed);
    assert(std::string(rcxmax_session_id()).empty());
    assert(std::string(rcxmax_closed_session_id())==expected);
    assert(std::string(rcxmax_closed_session_id()).empty());
}
int main(){
    for (size_t n=0;n<=3;++n) {
        test::device_count=n;
        std::string selected;
        const int rc=select_camera(nullptr,"Selected",selected);
        if (n==2) assert(rc==XMAX_OK && selected=="chosen-id");
        else assert(rc==XMAX_MEDIA_ERROR);
    }
    assert(test::released==4);
    mount("a","a"); finish("a");
    mount("a",""); finish("a");
    mount("","a"); finish("a");
    mount("",""); finish("");
    mount("a","b"); finish("");
    mount("a","a",0); finish("");
    mount("a","a",1); finish("");
    mount("a","a",-1,true,-1); finish("",-1);
    mount("a","a",-1,false); finish("",0); assert(!test::reads);
    mount("a","a"); assert(std::string(rcxmax_session_id())=="a"); test::id[0]=test::id[1]="b"; finish("");
    std::string valid(123,'i'); mount(valid, valid); finish(valid);
    mount(std::string(124,'x'),"a"); finish("");
    mount("a",std::string(127,'x')); finish("");
    mount("a",std::string(128,'x')); finish("");
    mount("a","a"); assert(rcxmax_close()==1);
    int code;
    assert(rcxmax_start_v3(nullptr,nullptr,0,nullptr,nullptr,0,test::cancel_now,&code,nullptr,0,0,1,1)==-1);
    assert(std::string(rcxmax_closed_session_id()).empty());
    assert(rcxmax_close()==0);
    test::adaptive=0;
    for (int u=1;u<=5;++u) for(int d=1;d<=5;++d) {
        assert(apply_quality(nullptr,0,u,d,test::allow,&code)==0);
        assert(test::up==u && test::down==d && code==0);
    }
    assert(test::up_calls==25 && test::down_calls==25);
    test::adaptive=1;
    assert(apply_quality(nullptr,1,1,1,test::allow,&code)==0);
    assert(test::up_calls==25 && test::down_calls==25);
    test::adaptive=0;
    test::bad=1; assert(apply_quality(nullptr,0,2,3,test::allow,&code)==-12);
    test::bad=2; assert(apply_quality(nullptr,0,2,3,test::allow,&code)==-13);
    test::bad=3; assert(apply_quality(nullptr,0,2,3,test::allow,&code)==-14);
    test::bad=4; assert(apply_quality(nullptr,0,2,3,test::allow,&code)==-14);
    assert(apply_quality(nullptr,0,2,3,test::cancel_now,&code)==-1);
    std::puts("OK: 4 camera selections, 15 ID checks, 25 manual pairs, adaptive bypass, setter errors, readback mismatch, cancellation");
}
