import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'package:printing/printing.dart';

class ReportPdfService {
  static Future<void> share({
    required String plate,
    required String vin,
    required Map<String, dynamic> result,
  }) async {
    final regular = await PdfGoogleFonts.notoSansRegular();
    final bold = await PdfGoogleFonts.notoSansBold();
    final report = result['report'] is Map ? result['report'] as Map : {};
    final vehicle = report['vehicle'] is Map ? report['vehicle'] as Map : {};
    final sections = report['sections'] is Map ? report['sections'] as Map : {};
    final pdf = pw.Document();
    final now = DateTime.now();
    final date = '${now.day.toString().padLeft(2, '0')}.${now.month.toString().padLeft(2, '0')}.${now.year}';
    final make = vehicle['make']?.toString() ?? '';
    final model = vehicle['model']?.toString() ?? '';
    final name = [make, model].where((v) => v.trim().isNotEmpty).join(' ');
    final labels = <String, String>{
      'owners': 'История владельцев',
      'accidents': 'История ДТП',
      'restrictions': 'Ограничения ГИБДД',
      'pledge': 'Залог автомобиля',
      'mileage': 'История пробега',
      'technical_inspections': 'Техосмотры',
      'insurance': 'ОСАГО',
      'taxi': 'Использование в такси',
      'ads': 'История объявлений',
      'vin_decode': 'Расшифровка VIN',
    };
    String statusText(dynamic section) {
      if (section is! Map) return 'Нет данных';
      switch (section['status']) {
        case 'found': return 'Есть сведения — требуется изучение';
        case 'not_found': return 'Совпадений не найдено в источнике';
        case 'error': return 'Ошибка получения данных';
        case 'not_connected': return 'Источник не подключён';
        default: return section['message']?.toString() ?? 'Статус неизвестен';
      }
    }

    pdf.addPage(pw.MultiPage(
      pageFormat: PdfPageFormat.a4,
      margin: const pw.EdgeInsets.all(38),
      theme: pw.ThemeData.withFont(base: regular, bold: bold),
      build: (context) => [
        pw.Text('AutoCheck', style: pw.TextStyle(font: bold, fontSize: 24, color: PdfColors.blue800)),
        pw.Text('ОТЧЁТ О ПРОВЕРКЕ АВТОМОБИЛЯ', style: pw.TextStyle(font: bold, fontSize: 14)),
        pw.SizedBox(height: 5),
        pw.Text('Дата формирования: $date', style: pw.TextStyle(font: regular, fontSize: 9)),
        pw.Divider(),
        pw.Text('Автомобиль', style: pw.TextStyle(font: bold, fontSize: 13)),
        pw.SizedBox(height: 5),
        pw.Text('Марка и модель: ${name.isEmpty ? 'не определены' : name}'),
        pw.Text('Год выпуска: ${vehicle['year'] ?? 'не определён'}'),
        pw.Text('Госномер: ${plate.isEmpty ? 'не указан' : plate}'),
        pw.Text('VIN: ${vin.isEmpty ? 'не указан' : vin}'),
        pw.SizedBox(height: 12),
        pw.Text('Результаты разделов', style: pw.TextStyle(font: bold, fontSize: 13)),
        pw.SizedBox(height: 6),
        ...labels.entries.map((entry) {
          final section = sections[entry.key];
          return pw.Container(
            padding: const pw.EdgeInsets.symmetric(vertical: 5),
            decoration: const pw.BoxDecoration(
              border: pw.Border(bottom: pw.BorderSide(color: PdfColors.grey300, width: 0.5)),
            ),
            child: pw.Row(
              crossAxisAlignment: pw.CrossAxisAlignment.start,
              children: [
                pw.Expanded(flex: 4, child: pw.Text(entry.value, style: pw.TextStyle(font: bold, fontSize: 9))),
                pw.Expanded(flex: 5, child: pw.Text(statusText(section), style: pw.TextStyle(font: regular, fontSize: 9))),
              ],
            ),
          );
        }),
        pw.SizedBox(height: 14),
        pw.Text('Важно', style: pw.TextStyle(font: bold, fontSize: 11)),
        pw.Text(
          'Отчёт отражает только сведения, полученные из подключённых источников на момент формирования. '
          'Отсутствие сведений или неподключённый источник не подтверждают юридическую чистоту автомобиля. '
          'Перед покупкой самостоятельно проверьте документы, VIN на автомобиле и актуальные сведения в официальных реестрах.',
          style: pw.TextStyle(font: regular, fontSize: 9, lineSpacing: 2),
        ),
        pw.SizedBox(height: 18),
        pw.Text('Сформировано приложением AutoCheck', style: pw.TextStyle(font: regular, fontSize: 8, color: PdfColors.grey700)),
      ],
    ));

    await Printing.sharePdf(bytes: await pdf.save(), filename: 'AutoCheck_report.pdf');
  }
}
