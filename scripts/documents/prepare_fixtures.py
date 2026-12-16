"""Regenerate fictional document fixtures locally without network or model calls."""

import argparse
import hashlib
import io
import json
import random
import zlib
from pathlib import Path

import segno
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2] / "tests/document_extraction_fixtures"
DISCOUNT_ROOT = Path(__file__).resolve().parents[2] / "tests/fixtures/receipt-discount"
LINES_ROOT = Path(__file__).resolve().parents[2] / "tests/fixtures/receipt-lines"
SPLIT_ROOT = LINES_ROOT.with_name("receipt-split")
SYNTHETIC = "FICTICIO / SYNTHETIC - NO ES UN COMPROBANTE REAL"


def write_pdf(path: Path, pages: list[list[str]], *, compress: bool = False) -> None:
    """Extend the synthetic_ingestion renderer's deterministic PDF object layout."""
    page_ids = [4 + index * 2 for index in range(len(pages))]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{n} 0 R' for n in page_ids)}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    for page_id, lines in zip(page_ids, pages, strict=True):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>".encode()
        )
        escaped = [
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            for line in lines
        ]
        stream = (
            "BT /F1 11 Tf 30 550 Td 28 TL "
            + " ".join(f"({line}) Tj T*" for line in escaped)
            + " ET"
        ).encode("cp1252")
        if compress:
            stream = zlib.compress(stream)
        objects.append(
            b"<< /Length "
            + str(len(stream)).encode()
            + (b" /Filter /FlateDecode" if compress else b"")
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    path.write_bytes(output)


def render_lines(lines: list[str]) -> Image.Image:
    image = Image.new("RGB", (1100, 700), (244, 241, 233))
    # Embedded bitmap glyphs avoid host FreeType rasterization differences.
    font = ImageFont.load_default_imagefont()
    for index, line in enumerate(lines):
        bounds = font.getbbox(line)
        glyphs = Image.new("L", (bounds[2], bounds[3]))
        ImageDraw.Draw(glyphs).text((0, 0), line, fill=255, font=font)
        glyphs = glyphs.resize(
            (glyphs.width * 3, glyphs.height * 3), Image.Resampling.NEAREST
        )
        image.paste((40, 40, 40), (35, 35 + index * 65), glyphs)
    return image


def generate_rendered(root: Path, output: Path) -> None:
    """Render the one-page receipts ``root`` lists in its synthetic source."""

    output.mkdir(parents=True, exist_ok=True)
    for sample in json.loads((root / "synthetic-source.json").read_text()):
        render_lines(sample["pages"][0]).save(output / sample["file"])


def generate_discount(output: Path) -> None:
    generate_rendered(DISCOUNT_ROOT, output)


def generate_lines(output: Path) -> None:
    generate_rendered(LINES_ROOT, output)


def _invoice_lines(invoice: dict, item: str) -> list[str]:
    return [
        SYNTHETIC,
        f"FACTURA DE CREDITO FISCAL       NCF {invoice['ncf']}",
        invoice["merchant"],
        f"RNC Emisor {invoice['rnc']}        Fecha {invoice['occurred_on']}",
        f"RNC Comprador {invoice['buyer_rnc']}",
        "----------------------------------",
        f"1 x {item:<21} {invoice['subtotal']:>8}",
        f"Subtotal DOP              {invoice['subtotal']:>8}",
        f"ITBIS 18%                 {invoice['itbis']:>8}",
        f"TOTAL DOP                 {invoice['total']:>8}",
    ]


def _split_photo(layout: dict, expected: dict, lines: list[list[str]]) -> Image.Image:
    papers = [render_lines(page) for page in lines]
    invoices = expected["invoices"]
    for number in layout.get("qr", []):
        invoice = invoices[number - 1]
        url = (
            "https://ecf.dgii.gov.do/ecf/ConsultaTimbre"
            f"?RncEmisor={invoice['rnc']}&ENCF={invoice['ncf']}&MontoTotal={invoice['total']}"
        )
        stream = io.BytesIO()
        segno.make(url, error="m").save(stream, kind="png", scale=6)
        with Image.open(stream) as qr:
            papers[number - 1].paste(qr, (730, 335))
    if "duplicate" in expected:
        papers.insert(1, papers[expected["duplicate"] - 1])
    if "card_slip" in expected:
        paid = invoices[expected["card_slip"] - 1]
        slip = render_lines(
            [
                SYNTHETIC,
                "COMPROBANTE DE PAGO CON TARJETA",
                paid["merchant"],
                f"Fecha {paid['occurred_on']}",
                "TARJETA **** 0000           APROBADO",
                f"MONTO PAGADO DOP {paid['total']}",
                "COPIA DEL CLIENTE",
            ]
        )
        papers.append(slip.crop((0, 0, slip.width, 510)))

    canvas = Image.new("L", layout["canvas"], 165)
    for paper, (x, y, angle) in reversed(
        list(zip(papers, layout["placements"], strict=True))
    ):
        if layout.get("stacked"):
            paper = ImageOps.expand(paper, (0, 100, 0, 0), fill=paper.getpixel((0, 0)))
        rotated = paper.convert("LA").rotate(angle, Image.Resampling.BICUBIC, expand=True)
        mask = rotated.getchannel("A")
        canvas.paste(115, (x + 9, y + 12), mask.filter(ImageFilter.GaussianBlur(6)))
        canvas.paste(rotated.getchannel("L"), (x, y), mask)
    canvas.thumbnail((2400, 2100), Image.Resampling.LANCZOS)
    noise = random.Random(2929).randbytes(canvas.width * canvas.height)
    specks = Image.frombytes("L", canvas.size, noise).point(lambda n: 12 if n < 3 else 0)
    return ImageChops.subtract(canvas.filter(ImageFilter.GaussianBlur(0.55)), specks)


def generate_split(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    layouts = json.loads((SPLIT_ROOT / "synthetic-source.json").read_text())
    manifest_path = SPLIT_ROOT / "measurement-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["fixtures"]:
        path = output / Path(entry["path"]).name
        layout = layouts[entry["id"]]
        expected = entry["expected"]
        lines = [
            _invoice_lines(invoice, item)
            for invoice, item in zip(expected["invoices"], layout["items"], strict=True)
        ]
        if path.suffix == ".pdf":
            first, second = lines
            write_pdf(
                path,
                [
                    [*first[:5], "Continua en la pagina 2"],
                    [SYNTHETIC, "Continuacion de la pagina 1", *first[5:], "", *second],
                ],
                compress=True,
            )
        else:
            _split_photo(layout, expected, lines).save(path)
        entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (output / manifest_path.name).write_text(json.dumps(manifest, indent=2) + "\n")


def generate(output: Path) -> None:
    generate_split(SPLIT_ROOT if output == ROOT else output / "receipt-split")
    output.mkdir(parents=True, exist_ok=True)
    specification = json.loads((ROOT / "synthetic-source.json").read_text())
    for sample in specification:
        path = output / sample["file"]
        if path.suffix == ".pdf":
            write_pdf(path, sample["pages"])
        else:
            image = render_lines(sample["pages"][0])
            if sample["id"] == "unreadable":
                ImageDraw.Draw(image).rectangle((30, 155, 1060, 640), fill=(80, 80, 80))
            image.save(path)
    manifest_path = ROOT / "manifest.json"
    if manifest_path.exists() and output == ROOT:
        manifest = json.loads(manifest_path.read_text())
        for sample in manifest["samples"]:
            sample["sha256"] = hashlib.sha256(
                (output / sample["file"]).read_bytes()
            ).hexdigest()
            if "original_labels" in sample:
                sample["labels_sha256"] = hashlib.sha256(
                    (output / sample["original_labels"]).read_bytes()
                ).hexdigest()
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT)
    parser.add_argument(
        "--discount",
        action="store_true",
        help="Render the discount receipts for the live measurement instead.",
    )
    parser.add_argument(
        "--lines",
        action="store_true",
        help="Render the goods-and-services receipts for the live measurement instead.",
    )
    args = parser.parse_args()
    if args.discount:
        generate_discount(args.output if args.output != ROOT else DISCOUNT_ROOT)
    elif args.lines:
        generate_lines(args.output if args.output != ROOT else LINES_ROOT)
    else:
        generate(args.output)
