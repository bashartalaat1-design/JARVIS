"""Tests for jarvis.android.app_index: «افتح واتساب» must find com.whatsapp.

The installed list is Bashar's own `pm list packages -3` from his Realme, 23 Dec 2026.
"""

from __future__ import annotations

import subprocess

import pytest

from jarvis.android import adb_server
from jarvis.android.adb_server import Adb
from jarvis.android.app_catalog import CATALOG
from jarvis.android.app_index import (
    describe,
    describe_installed,
    label_for,
    launch,
    parse_package_list,
    resolve,
)

HIS_PACKAGES = """
org.chromium.webapk.ae4e76edb20ee3fef_v2 com.dywx.larkplayer com.adobe.psmobile com.vivago.ai
com.ludo.king com.snapchat.android com.google.android.apps.youtube.music com.etisalat.flous
com.sofascore.results com.coloros.backuprestore com.foxdebug.acodefree com.coloros.onekeylockscreen
com.game.bakasa com.yg.bike.racinggame com.footballauction.app com.github.android com.adeeb.partygames
cn.wps.moffice_eng com.dts.freefiremax org.zwanoo.android.speedtest eg.gov.tra com.precepo.app
com.openai.chatgpt com.google.android.videos com.prism.live com.google.android.apps.bard
com.epicgames.fortnite com.live.ayatvpro com.fawry.myfawry com.lge.mobilegamepadwifi
com.legend.smartwatch.electronicbadge.android com.carry1st.shop com.google.android.apps.chromecast.app
com.booking com.microsoft.office.outlook com.mojang.minecraftpe com.nahdetmisr.adwaa com.whatsapp
com.yg.sf.minigames com.adobe.lrmobile com.google.android.apps.docs com.google.android.contactkeys
com.haier.uhome.uplus.seasia com.anthropic.claude com.microsoft.appmanager com.spinthewheeldecider
com.dramawave.app org.chromium.webapk.a1f934def1f33f4f6_v2 com.sporcle.party com.drama.mp4
com.microsoft.office.word com.ofss.obdx.and.nbe.com.eg com.zhiliao.musically.livewallpaper
org.chromium.webapk.a11f116ac13b1bbc9_v2 org.chromium.webapk.ada0aa01a6f666724_v2
io.appground.blek com.nekki.shadowfight com.azefsw.audioconnect org.telegram.messenger
com.google.android.safetycore com.etisalat com.vincentb.MobControl com.tdm.manager com.deepseek.chat
com.atknsyl.weaponmaster jp.konami.pesam com.uptimerobot com.omniadb.host com.pubg.krmobile
org.chromium.webapk.ae8ed472f1fb81973_v2 ph.spacedesk.beta com.apkpure.aegon com.instagram.android
com.qoder.mobile com.google.android.apps.subscriptions.red com.falah.app com.canva.editor
com.lenovo.anyshare.gps com.itechgemini.code_ai com.lgeha.nuts com.wb.goog.mkx
com.zhiliaoapp.musically com.google.android.apps.tachyon com.facebook.orca com.sneig.livedrama
com.tencent.igoppo com.xt.retouchoversea com.google.android.apps.accessibility.voiceaccess
com.ew.superbilliards com.fragileheart.alarmclock com.google.android.apps.docs.editors.docs
app.source.getcontact com.google.android.apps.magazines osco.games
org.chromium.webapk.ac546353244b2eaea_v2 com.google.android.apps.podcasts com.spotify.music
cc.forestapp gg.hro.kingsleague com.activision.callofduty.shooter gr.nikolasspyr.integritycheck
com.ea.gp.fifamobile com.instantbits.cast.webvideo org.chromium.webapk.a7292db18765c19c0_v2
tech.butterfly.app com.horizons.tut com.truecaller co.instinct.mobile
com.valvesoftware.android.steam.community com.unimob.stickman.master.shadow.premium
com.wb.goog.hotd.socialstrategy org.chromium.webapk.a245fef30260041f6_v2 com.pl.premierleague
org.chromium.webapk.a7ceb667bc71d20d4_v2 advanced.scientific.calculator.calc991.plus
com.yg.designphone.case gtpay.gtronicspay.com jp.konami.duellinks com.discord
com.nitg.aic.englishlearning com.TE.WEWallet com.realmecomm.app com.netshort.abroad
com.intsig.cspdf com.canvaevents.canva com.uefa.ucl pro.ttstickers.app com.picsart.studio
com.yg.mini.games com.jb.bluetoothbuttons com.intsig.camscanner sinet.startup.inDriver
com.Gameplier.TheGhost org.mozilla.firefox com.coloros.note com.lemon.lvoverseas
com.dev47apps.obsdroidcam com.muhammedhashim.misk_app com.ucare.we com.orange.mobinilandme
com.facebook.katana com.walid.maktbti com.oneplus.brickmode com.hotplay.thebees
com.egyptianbanks.instapay com.cloudflare.onedotonedotonedotone com.anghami com.google.earth
com.supercell.clashroyale
""".split()

HIS_SYSTEM_LIST = """package:advanced.scientific.calculator.calcapp
package:android
package:android.autoinstalls.config.oppo
package:com.android.settings
"""


def test_package_rows_are_read_and_deduplicated():
    text = "package:com.whatsapp\npackage:com.whatsapp\n\npackage:com.android.settings\n"
    assert parse_package_list(text) == ["com.whatsapp", "com.android.settings"]


def test_every_installed_package_resolves_to_itself():
    for package in HIS_PACKAGES:
        resolution = resolve(package, HIS_PACKAGES)
        assert resolution.status == "ok", package
        assert resolution.package == package, package


def test_the_catalog_covers_the_apps_he_actually_has():
    installed = set(HIS_PACKAGES)
    covered = {package for package, _label, _aliases in CATALOG if package in installed}
    missing = sorted(installed - covered)
    # Web apps have no name to say; everything else must be in the catalog.
    assert all("chromium.webapk" in package for package in missing), missing


@pytest.mark.parametrize(
    "said,package",
    [
        ("واتساب", "com.whatsapp"),
        ("الواتساب", "com.whatsapp"),
        ("واتس اب", "com.whatsapp"),
        ("وتساب", "com.whatsapp"),
        ("تليجرام", "org.telegram.messenger"),
        ("انستجرام", "com.instagram.android"),
        ("انستقرام", "com.instagram.android"),
        ("فيسبوك", "com.facebook.katana"),
        ("فيس", "com.facebook.katana"),
        ("ماسنجر", "com.facebook.orca"),
        ("سناب", "com.snapchat.android"),
        ("ديسكورد", "com.discord"),
        ("سبوتيفاي", "com.spotify.music"),
        ("انغامي", "com.anghami"),
        ("يوتيوب ميوزيك", "com.google.android.apps.youtube.music"),
        ("تيك توك", "com.zhiliaoapp.musically"),
        ("شات جي بي تي", "com.openai.chatgpt"),
        ("كلود", "com.anthropic.claude"),
        ("ديب سيك", "com.deepseek.chat"),
        ("جيميناي", "com.google.android.apps.bard"),
        ("جيت هب", "com.github.android"),
        ("فايرفوكس", "org.mozilla.firefox"),
        ("درايف", "com.google.android.apps.docs"),
        ("وورد", "com.microsoft.office.word"),
        ("اوتلوك", "com.microsoft.office.outlook"),
        ("دبليو بي اس", "cn.wps.moffice_eng"),
        ("فوتوشوب", "com.adobe.psmobile"),
        ("لايت روم", "com.adobe.lrmobile"),
        ("كانفا", "com.canva.editor"),
        ("بيكس ارت", "com.picsart.studio"),
        ("كام سكانر", "com.intsig.camscanner"),
        ("كاب كات", "com.lemon.lvoverseas"),
        ("ترو كولر", "com.truecaller"),
        ("بوكينج", "com.booking"),
        ("سوفا سكور", "com.sofascore.results"),
        ("بريمير ليج", "com.pl.premierleague"),
        ("دوري الابطال", "com.uefa.ucl"),
        ("فيفا", "com.ea.gp.fifamobile"),
        ("ببجي", "com.pubg.krmobile"),
        ("فري فاير", "com.dts.freefiremax"),
        ("ماين كرافت", "com.mojang.minecraftpe"),
        ("فورتنايت", "com.epicgames.fortnite"),
        ("كلاش رويال", "com.supercell.clashroyale"),
        ("لودو", "com.ludo.king"),
        ("ستيم", "com.valvesoftware.android.steam.community"),
        ("فوري", "com.fawry.myfawry"),
        ("انستا باي", "com.egyptianbanks.instapay"),
        ("اتصالات", "com.etisalat"),
        ("اورنج", "com.orange.mobinilandme"),
        ("دبليو اي", "com.ucare.we"),
        ("الاهلي موبايل", "com.ofss.obdx.and.nbe.com.eg"),
        ("الملاحظات", "com.coloros.note"),
        ("المنبه", "com.fragileheart.alarmclock"),
        ("مستندات جوجل", "com.google.android.apps.docs.editors.docs"),
        ("جوجل مييت", "com.google.android.apps.tachyon"),
        ("بودكاست", "com.google.android.apps.podcasts"),
        ("اخبار جوجل", "com.google.android.apps.magazines"),
        ("جوجل ايرث", "com.google.earth"),
        ("جوجل هوم", "com.google.android.apps.chromecast.app"),
        ("ابتايم روبوت", "com.uptimerobot"),
        ("سبيد تست", "org.zwanoo.android.speedtest"),
        ("درويد كام", "com.dev47apps.obsdroidcam"),
        ("سبيس ديسك", "ph.spacedesk.beta"),
        ("قفل الشاشة", "com.coloros.onekeylockscreen"),
        ("النسخ الاحتياطي", "com.coloros.backuprestore"),
        ("اكواد", "com.foxdebug.acodefree"),
        ("فلاح", "com.falah.app"),
        ("انستنكت", "co.instinct.mobile"),
        ("اومني", "com.omniadb.host"),
        ("سي اس بي دي اف", "com.intsig.cspdf"),
        ("ريتوش", "com.xt.retouchoversea"),
        ("لينك ويندوز", "com.microsoft.appmanager"),
        ("كودر", "com.qoder.mobile"),
        ("يوتيوب بريميوم", "com.google.android.apps.subscriptions.red"),
        ("بلاي فيلمز", "com.google.android.videos"),
        ("مكتبتي", "com.walid.maktbti"),
        ("مسك", "com.muhammedhashim.misk_app"),
        ("اضواء", "com.nahdetmisr.adwaa"),
        ("قرآن", "com.live.ayatvpro"),
        ("كاري", "com.carry1st.shop"),
        ("تعلم انجليزي", "com.nitg.aic.englishlearning"),
        ("العاب جماعية", "com.adeeb.partygames"),
        ("بلياردو", "com.ew.superbilliards"),
        ("لارك", "com.dywx.larkplayer"),
        ("بكاسة", "com.game.bakasa"),
        ("هيئة الاتصالات", "eg.gov.tra"),
        ("شير ايت", "com.lenovo.anyshare.gps"),
        ("جيت كونتاكت", "app.source.getcontact"),
        ("عجلة الحظ", "com.spinthewheeldecider"),
        ("اند رايف", "sinet.startup.inDriver"),
        ("شادو فايت", "com.nekki.shadowfight"),
        ("كول اوف ديوتي", "com.activision.callofduty.shooter"),
        ("اي فوتبول", "jp.konami.pesam"),
        ("مورتال كومبات", "com.wb.goog.mkx"),
    ],
)
def test_his_words_resolve_to_the_package(said, package):
    resolution = resolve(said, HIS_PACKAGES)
    assert resolution.status == "ok", (said, resolution)
    assert resolution.package == package


SYSTEM_PACKAGES = [
    "com.oplus.camera",
    "com.coloros.gallery3d",
    "com.android.settings",
    "com.android.chrome",
    "com.google.android.gm",
    "com.android.vending",
    "com.google.android.deskclock",
    "com.google.android.calendar",
]


@pytest.mark.parametrize(
    "said,package",
    [
        ("كاميرا", "com.oplus.camera"),
        ("معرض", "com.coloros.gallery3d"),
        ("الاعدادات", "com.android.settings"),
        ("كروم", "com.android.chrome"),
        ("جيميل", "com.google.android.gm"),
        ("بلاي ستور", "com.android.vending"),
        ("الساعة", "com.google.android.deskclock"),
        ("التقويم", "com.google.android.calendar"),
    ],
)
def test_the_phones_own_apps_resolve_when_the_full_list_is_passed(said, package):
    resolution = resolve(said, HIS_PACKAGES + SYSTEM_PACKAGES)
    assert resolution.status == "ok", (said, resolution)
    assert resolution.package == package


def test_english_names_work_too():
    assert resolve("instagram", HIS_PACKAGES).package == "com.instagram.android"
    assert resolve("youtube music", HIS_PACKAGES).package == "com.google.android.apps.youtube.music"
    assert resolve("chatgpt", HIS_PACKAGES).package == "com.openai.chatgpt"


def test_a_misspelling_still_lands_on_the_app():
    resolution = resolve("انستجراام", HIS_PACKAGES)
    assert resolution.status == "ok"
    assert resolution.package == "com.instagram.android"
    assert resolution.how == "fuzzy"


def test_an_app_that_is_not_installed_is_named_not_confused_with_a_missing_one():
    resolution = resolve("زووم", HIS_PACKAGES)
    assert resolution.status == "not_installed"
    assert resolution.package is None
    assert "us.zoom.videomeetings" in resolution.candidates
    assert "مش متثبت" in describe(resolution)


def test_the_refusal_lists_his_apps_by_name_not_system_packages():
    sentence = describe(resolve("برنامج مش موجود خالص", HIS_PACKAGES), HIS_PACKAGES)
    assert "Lark Player" in sentence
    assert "com.dywx.larkplayer" not in sentence
    assert "advanced.scientific.calculator" not in sentence


def test_the_refusal_says_so_when_it_could_not_read_the_list():
    assert "قايمة التطبيقات" in describe(resolve("برنامج مش موجود خالص", []), [])


def test_the_installed_list_reads_as_names():
    sentence = describe_installed(HIS_PACKAGES[:5])
    assert "WhatsApp" in sentence or "Lark Player" in sentence


def test_a_package_with_no_catalog_row_still_shows_something():
    assert label_for("org.chromium.webapk.abc_v2") == "org.chromium.webapk.abc_v2"


# ------------------------------------------------------------------- launching


class FakeRunner:
    def __init__(self, responses):
        self.calls = []
        self.responses = responses

    def __call__(self, argv, env, timeout):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        for matcher, code, out, err in self.responses:
            if matcher in joined:
                return subprocess.CompletedProcess(list(argv), code, out, err)
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    @property
    def flat(self):
        return " | ".join(" ".join(c[1:]) for c in self.calls)


def make_adb(runner, monkeypatch):
    monkeypatch.setattr(adb_server, "port_open", lambda port, **kw: False)
    return Adb("C:/JARVIS/vendor/platform-tools/adb.exe", port=5038, environ={"PATH": ""}, runner=runner)


def test_launch_uses_monkey_and_reports_the_package(monkeypatch):
    runner = FakeRunner([("monkey", 0, "Events injected: 1", "")])
    result = launch(make_adb(runner, monkeypatch), "192.168.1.2:5555", "com.whatsapp")
    assert result.ok
    assert result.method == "monkey"
    assert result.package == "com.whatsapp"
    assert "monkey -p com.whatsapp -c android.intent.category.LAUNCHER 1" in runner.flat


def test_a_monkey_abort_falls_back_to_am_start_with_the_resolved_activity(monkeypatch):
    runner = FakeRunner(
        [
            ("monkey", 0, "** No activities found to run, monkey aborted.", ""),
            ("resolve-activity", 0, "priority=0\ncom.whatsapp/com.whatsapp.Main\n", ""),
            ("am start", 0, "Starting: Intent", ""),
        ]
    )
    result = launch(make_adb(runner, monkeypatch), "S", "com.whatsapp")
    assert result.ok
    assert result.method == "am_start"
    assert result.component == "com.whatsapp/com.whatsapp.Main"
    assert "am start -n com.whatsapp/com.whatsapp.Main" in runner.flat


def test_a_launch_that_failed_says_why_instead_of_claiming_success(monkeypatch):
    runner = FakeRunner(
        [
            ("monkey", 0, "** No activities found to run, monkey aborted.", ""),
            ("resolve-activity", 1, "", "Error: Activity not found"),
        ]
    )
    result = launch(make_adb(runner, monkeypatch), "S", "com.ghost")
    assert not result.ok
    assert result.detail


def test_the_sentence_names_the_package_that_was_opened():
    sentence = describe(resolve("واتساب", HIS_PACKAGES))
    assert "com.whatsapp" in sentence
    assert "WhatsApp" in sentence
