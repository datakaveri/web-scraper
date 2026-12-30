"""Makes sample_health_sources.pdf: a small source list on health in India with real clickable links."""
import pymupdf
SECTIONS = [
 ("Overviews", [
   ("Healthcare in India (Wikipedia article with tables)", "https://en.wikipedia.org/wiki/Healthcare_in_India"),
   ("WHO India country page (news and reports)", "https://www.who.int/india"),
 ]),
 ("Government sources", [
   ("ICMR, Indian Council of Medical Research (reports and PDFs)", "https://www.icmr.gov.in/"),
   ("MoSPI, statistics ministry (page built by JavaScript, press releases)", "https://www.mospi.gov.in/"),
   ("Government of Karnataka portal", "https://karnataka.gov.in/"),
 ]),
 ("Research search", [
   ("PubMed (search: Karnataka hospital)", "https://pubmed.ncbi.nlm.nih.gov/"),
 ]),
 ("Direct file", [
   ("ISRO workshop flyer (PDF)", "https://www.isro.gov.in/media_isro/pdf/ISRO_ESA_GEOGLAM_Workshop_Flyer_30092026.pdf"),
 ]),
]
doc = pymupdf.open(); page = doc.new_page()
page.insert_text((50, 60), "Sample sources: health in India", fontsize=17)
page.insert_text((50, 80), "Test input for the scraping pipeline. Every blue line is a clickable link.", fontsize=9, color=(.4, .4, .4))
y = 115
for head, links in SECTIONS:
    page.insert_text((50, y), head, fontsize=12); y += 20
    for text, url in links:
        page.insert_text((62, y), text, fontsize=10.5, color=(0.1, 0.3, 0.75))
        w = pymupdf.get_text_length(text, fontsize=10.5)
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(62, y - 11, 62 + w, y + 3), "uri": url})
        page.insert_text((62, y + 12), url, fontsize=7.5, color=(.45, .45, .45)); y += 30
    y += 8
doc.save("sample_health_sources.pdf"); print("sample_health_sources.pdf written")
