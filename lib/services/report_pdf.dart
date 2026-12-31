import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'package:printing/printing.dart';
import 'package:http/http.dart' as http;

import 'autocheck_api.dart';

class ReportPdfService {
  static const Map<String, String> _sectionLabels = {
    'owners': 'История регистрации и владельцы',
    'accidents': 'История ДТП',
    'restrictions': 'Ограничения регистрации',
    'pledge': 'Залоги',
    'leasing': 'Лизинг',
    'wanted': 'Розыск',
    'customs': 'Таможенное оформление',
    'utilization': 'Утилизационный сбор',
    'fines': 'Штрафы',
    'gibdd_status': 'Проверка ГИБДД',
    'mileage': 'История пробега',
    'technical_inspections': 'Технические осмотры',
    'insurance': 'Страхование и ОСАГО',
    'taxi': 'Использование в такси',
    'ads': 'История объявлений',
    'vin_decode': 'Расшифровка VIN',
  };

  static const Map<String, String> _fieldLabels = {
    'vin': 'VIN',
    'plate': 'Госномер',
    'marka': 'Марка',
    'make': 'Марка',
    'model': 'Модель',
    'markaModel': 'Марка и модель',
    'year': 'Год выпуска',
    'bodyNumber': 'Номер кузова',
    'color': 'Цвет кузова',
    'engineVolume': 'Объём двигателя, см³',
    'enginePower': 'Мощность двигателя, л.с.',
    'engineNumber': 'Номер двигателя',
    'engineType': 'Тип двигателя',
    'gearType': 'Привод',
    'transmission': 'Коробка передач',
    'ownerShipPeriod': 'Периоды владения',
    'ownerType': 'Тип владельца',
    'from': 'Начало периода',
    'to': 'Окончание периода',
    'lastOperation': 'Регистрационное действие',
    'region': 'Регион',
    'Probeg': 'Пробег, км',
    'mileage': 'Пробег, км',
    'DateString': 'Дата',
    'Date': 'Дата',
    'SourceName': 'Источник записи',
    'hasDtp': 'Есть сведения о ДТП',
    'accident': 'Происшествия',
    'date': 'Дата ДТП',
    'schemeUrl': 'Схема ДТП',
    'hasRestrict': 'Есть ограничения',
    'records': 'Записи',
    'type': 'Тип записи',
    'Description': 'Описание',
    'Number': 'Номер записи',
    'divType': 'Орган, наложивший ограничение',
    'osnOgr': 'Основание ограничения',
    'Country': 'Страна ввоза',
    'CountryShort': 'Код страны',
    'ReleaseDate': 'Дата выпуска',
    'pts': 'Номер ПТС',
    'count': 'Количество записей',
    'status': 'Статус',
  };

  static const Set<String> _technicalKeys = {
    'error',
    'requesttime',
    'requestdate',
    'hostname',
    'registertoken',
    'start',
    'end',
    'task',
    'taskid',
    'msg',
    'startrequest',
    'completerequest',
    'requestparams',
    'issrvavail',
    'needupdate',
    'credate',
    'creadate',
    'createdate',
    'mask',
    'previous',
    'previos',
  };

  static String _statusText(dynamic section) {
    if (section is! Map) return 'Нет данных';
    switch (section['status']) {
      case 'found':
        return 'Найдены сведения — требуется изучение';
      case 'not_found':
        return 'Записей не найдено в ответе источника';
      case 'error':
        return 'Источник вернул ошибку';
      case 'not_connected':
        return 'Источник не подключён';
      default:
        return section['message']?.toString() ?? 'Статус не определён';
    }
  }

  static String _fieldLabel(String key) => _fieldLabels[key] ?? key.replaceAll('_', ' ');

  static String _formatData(dynamic value, {int depth = 0}) {
    if (value == null) return '';
    if (depth > 8) return '…';
    if (value is Map) {
      final rows = <String>[];
      for (final entry in value.entries) {
        final key = entry.key.toString();
        if (_technicalKeys.contains(key.toLowerCase())) continue;
        final formatted = _formatData(entry.value, depth: depth + 1);
        if (formatted.isNotEmpty) {
          rows.add('${_fieldLabel(key)}: $formatted');
        }
      }
      return rows.join('\n');
    }
    if (value is List) {
      return value.asMap().entries.map((entry) {
        final formatted = _formatData(entry.value, depth: depth + 1);
        return formatted.isEmpty ? '' : '${entry.key + 1}. $formatted';
      }).where((line) => line.isNotEmpty).join('\n\n');
    }
    return value.toString();
  }

  static Future<void> shareProviderPdf(String url) async {
    // The backend returns a same-origin AutoCheck proxy URL. Resolve relative
    // paths against the configured API host; retain the provider-host fallback
    // for older cached report responses.
    final parsed = Uri.tryParse(url);
    if (parsed == null) {
      throw const FormatException('Недопустимая ссылка на PDF отчёт');
    }
    final uri = parsed.isAbsolute
        ? parsed
        : Uri.parse('${AutoCheckApi.baseUrl}/').resolve(url);
    final isAutoCheckProxy = uri.scheme == 'https' &&
        uri.host == Uri.parse(AutoCheckApi.baseUrl).host &&
        uri.path == '/reports/antiperekup/pdf';
    final isLegacyProviderUrl = uri.scheme == 'https' &&
        uri.host == 'antiperekup-app.ru' &&
        uri.path.startsWith('/api/b2/pdf/');
    if (!isAutoCheckProxy && !isLegacyProviderUrl) {
      throw const FormatException('Недопустимая ссылка на PDF отчёт');
    }
    final response = await http.get(uri).timeout(const Duration(seconds: 90));
    if (response.statusCode != 200 ||
        !(response.headers['content-type'] ?? '').toLowerCase().contains('application/pdf')) {
      throw Exception('Не удалось скачать оригинальный PDF отчёт (${response.statusCode})');
    }
    await Printing.sharePdf(
      bytes: response.bodyBytes,
      filename: 'AutoCheck_Antiperekup_report.pdf',
    ).timeout(const Duration(seconds: 60));
  }

  static Future<void> share({
    required String plate,
    required String vin,
    required Map<String, dynamic> result,
  }) async {
    // AntiPerekup already returns the complete, authoritative PDF. Never
    // rebuild it from AutoCheck's vehicle-only placeholder (empty sections).
    final providerPdfUrl = result['provider_pdf_url']?.toString().trim();
    if (providerPdfUrl != null && providerPdfUrl.isNotEmpty) {
      await shareProviderPdf(providerPdfUrl);
      return;
    }

    // Remote font downloads must not leave the UI waiting indefinitely.
    final regular = await PdfGoogleFonts.notoSansRegular()
        .timeout(const Duration(seconds: 20));
    final bold = await PdfGoogleFonts.notoSansBold()
        .timeout(const Duration(seconds: 20));
    final report = result['report'] is Map ? result['report'] as Map : {};
    final vehicle = report['vehicle'] is Map ? report['vehicle'] as Map : {};
    final sections = report['sections'] is Map ? report['sections'] as Map : {};
    final pdf = pw.Document();
    final now = DateTime.now();
    final date = '${now.day.toString().padLeft(2, '0')}.${now.month.toString().padLeft(2, '0')}.${now.year}';
    final make = vehicle['make']?.toString() ?? '';
    final model = vehicle['model']?.toString() ?? '';
    final name = [make, model].where((value) => value.trim().isNotEmpty).join(' ');
    final vehicleRows = <String, String>{
      'Год выпуска': vehicle['year']?.toString() ?? '',
      'Цвет кузова': vehicle['color']?.toString() ?? '',
      'Объём двигателя': vehicle['engine_volume']?.toString() ?? '',
      'Мощность двигателя': vehicle['engine_power']?.toString() ?? '',
      'Номер двигателя': vehicle['engine_number']?.toString() ?? '',
      'Тип двигателя': vehicle['engine_type']?.toString() ?? '',
      'Привод': vehicle['gear_type']?.toString() ?? '',
      'Коробка передач': vehicle['transmission']?.toString() ?? '',
      'ПТС': vehicle['pts']?.toString() ?? '',
      'Тип ТС': vehicle['category']?.toString() ?? '',
      'Номер кузова': vehicle['body_number']?.toString() ?? '',
    };

    pdf.addPage(pw.MultiPage(
      pageFormat: PdfPageFormat.a4,
      margin: const pw.EdgeInsets.all(34),
      theme: pw.ThemeData.withFont(base: regular, bold: bold),
      build: (context) => [
        pw.Text('AutoCheck', style: pw.TextStyle(font: bold, fontSize: 24, color: PdfColors.blue800)),
        pw.Text('ПОЛНЫЙ ОТЧЁТ О ПРОВЕРКЕ АВТОМОБИЛЯ', style: pw.TextStyle(font: bold, fontSize: 13)),
        pw.SizedBox(height: 5),
        pw.Text('Дата формирования: $date', style: pw.TextStyle(font: regular, fontSize: 9)),
        pw.Divider(),
        pw.Text('Автомобиль', style: pw.TextStyle(font: bold, fontSize: 13)),
        pw.SizedBox(height: 5),
        pw.Text('Марка и модель: ${name.isEmpty ? 'не определены' : name}'),
        pw.Text('Госномер: ${plate.isEmpty ? 'не указан' : plate}'),
        pw.Text('VIN: ${vin.isEmpty ? (vehicle['vin']?.toString() ?? 'не указан') : vin}'),
        ...vehicleRows.entries
            .where((entry) => entry.value.isNotEmpty)
            .map((entry) => pw.Text('${entry.key}: ${entry.value}')),
        pw.SizedBox(height: 14),
        pw.Text('Результаты проверки', style: pw.TextStyle(font: bold, fontSize: 13)),
        pw.SizedBox(height: 6),
        ..._sectionLabels.entries.map((entry) {
          final section = sections[entry.key];
          final data = section is Map ? _formatData(section['data']) : '';
          final message = section is Map ? section['message']?.toString() : null;
          return pw.Container(
            width: double.infinity,
            padding: const pw.EdgeInsets.symmetric(vertical: 7, horizontal: 5),
            decoration: const pw.BoxDecoration(
              border: pw.Border(bottom: pw.BorderSide(color: PdfColors.grey300, width: 0.5)),
            ),
            child: pw.Column(
              crossAxisAlignment: pw.CrossAxisAlignment.start,
              children: [
                pw.Text(entry.value, style: pw.TextStyle(font: bold, fontSize: 10)),
                pw.SizedBox(height: 2),
                pw.Text(_statusText(section), style: pw.TextStyle(font: bold, fontSize: 8, color: PdfColors.blueGrey700)),
                if (message != null && message.isNotEmpty)
                  pw.Text(message, style: pw.TextStyle(font: regular, fontSize: 8, color: PdfColors.grey700)),
                if (data.isNotEmpty) ...[
                  pw.SizedBox(height: 4),
                  pw.Text(data, style: pw.TextStyle(font: regular, fontSize: 8, lineSpacing: 2)),
                ],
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
          style: pw.TextStyle(font: regular, fontSize: 8, lineSpacing: 2),
        ),
        pw.SizedBox(height: 16),
        pw.Text('Сформировано приложением AutoCheck', style: pw.TextStyle(font: regular, fontSize: 8, color: PdfColors.grey700)),
      ],
    ));

    final bytes = await pdf.save().timeout(const Duration(seconds: 30));
    await Printing.sharePdf(
      bytes: bytes,
      filename: 'AutoCheck_full_report.pdf',
    ).timeout(const Duration(seconds: 60));
  }
}
