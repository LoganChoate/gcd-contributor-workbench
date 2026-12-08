"""Unit tests for Shogakukan-style non-Latin publisher name formatting."""

from __future__ import annotations

import unittest

from backend.gcd_db import format_publisher_display_name


class PublisherNameFormatterTests(unittest.TestCase):
    def test_latin_and_already_bracketed_preserved(self) -> None:
        self.assertEqual(format_publisher_display_name("Marvel"), "Marvel")
        self.assertEqual(
            format_publisher_display_name("Sociedade Editora A.L.M.A., Ltd.ª"),
            "Sociedade Editora A.L.M.A., Ltd.ª",
        )
        self.assertEqual(
            format_publisher_display_name("小学館 [Shogakukan]"),
            "小学館 [Shogakukan]",
        )
        self.assertEqual(
            format_publisher_display_name("SPE [Société Parisienne d'Edition]"),
            "SPE [Société Parisienne d'Edition]",
        )
        self.assertEqual(
            format_publisher_display_name("Modern Times [Μόντερν Τάιμς]"),
            "Modern Times [Μόντερν Τάιμς]",
        )

    def test_directional_and_bom_stripped(self) -> None:
        self.assertEqual(
            format_publisher_display_name("\u200eDouglas Lambert\u200f"),
            "Douglas Lambert",
        )
        self.assertEqual(
            format_publisher_display_name("\ufeff  講談社 [Kōdansha] "),
            "講談社 [Kōdansha]",
        )

    def test_curated_cjk_and_korean_publishers(self) -> None:
        self.assertEqual(format_publisher_display_name("三省堂"), "三省堂 [Sanseido]")
        self.assertEqual(
            format_publisher_display_name("美術出版社"), "美術出版社 [Bijutsu Shuppansha]"
        )
        self.assertEqual(format_publisher_display_name("玄光社"), "玄光社 [Genkosha]")
        self.assertEqual(format_publisher_display_name("水声社"), "水声社 [Suiseisha]")
        self.assertEqual(
            format_publisher_display_name("思文閣出版"), "思文閣出版 [Shibunkaku Shuppan]"
        )
        self.assertEqual(
            format_publisher_display_name("青文出版"), "青文出版 [Ching Win Publishing]"
        )
        self.assertEqual(
            format_publisher_display_name("대원씨아이"), "대원씨아이 [Daewon C.I.]"
        )

    def test_cyrillic_transliteration(self) -> None:
        self.assertEqual(
            format_publisher_display_name("Советский Союз", country_code="suhh"),
            "Советский Союз [Sovetskiy Soyuz]",
        )
        self.assertEqual(
            format_publisher_display_name("Български художник", country_code="bg"),
            "Български художник [Balgarski khudozhnik]",
        )
        self.assertEqual(
            format_publisher_display_name("Милутин С. Игњачевић", country_code="yu"),
            "Милутин С. Игњачевић [Milutin S. Ignjachevic]",
        )

    def test_greek_transliteration(self) -> None:
        self.assertEqual(
            format_publisher_display_name("Δραγούνης", country_code="gr"),
            "Δραγούνης [Dragounis]",
        )
        self.assertEqual(
            format_publisher_display_name("Εκδόσεις Μικρός Ήρως", country_code="gr"),
            "Εκδόσεις Μικρός Ήρως [Ekdoseis Mikros Iros]",
        )

    def test_japanese_kana_and_korean_hangul_jamo(self) -> None:
        self.assertEqual(
            format_publisher_display_name("デジタルカタパルト"),
            "デジタルカタパルト [Digital Catapult]",
        )
        self.assertEqual(
            format_publisher_display_name("カドカワ"),
            "カドカワ [Kadokawa]",
        )
        self.assertEqual(format_publisher_display_name("なかよひ"), "なかよひ [Nakayohi]")
        self.assertEqual(
            format_publisher_display_name("かっぱ"), "かっぱ [Kappa]"
        )
        self.assertEqual(
            format_publisher_display_name("절대교감"), "절대교감 [Jeoldaegyogam]"
        )
        self.assertEqual(
            format_publisher_display_name("영상출판미디어"),
            "영상출판미디어 [Yeongsangchulpan Media]",
        )
        self.assertEqual(
            format_publisher_display_name("한빛"),
            "한빛 [Hanbit]",
        )

    def test_arabic_hebrew_georgian_armenian_thai(self) -> None:
        self.assertEqual(
            format_publisher_display_name("دار الهلال"),
            "دار الهلال [Dar Al-Hilal]",
        )
        self.assertEqual(
            format_publisher_display_name("תה ויסוצקי (Wissotzky Tea Company)"),
            "תה ויסוצקי (Wissotzky Tea Company) [Wissotzky Tea Company]",
        )
        self.assertEqual(format_publisher_display_name("שלום"), "שלום [Shlvm]")
        self.assertEqual(format_publisher_display_name("თბილისი"), "თბილისი [Tbilisi]")
        self.assertEqual(format_publisher_display_name("Երևան"), "Երևան [Erevan]")
        self.assertEqual(format_publisher_display_name("สยาม"), "สยาม [Syam]")

    def test_notes_hint_fallback_for_unmapped_hanzi(self) -> None:
        out = format_publisher_display_name(
            "未知出版社",
            notes="English Translation: Unknown Press Ltd.; founded 1999",
        )
        self.assertEqual(out, "未知出版社 [Unknown Press Ltd]")


if __name__ == "__main__":
    unittest.main()
