import 'package:flutter/material.dart';

import '../services/auth_api.dart';
import '../services/report_pdf.dart';
import '../screens/sale_contract_screen.dart';

class FullReportAction extends StatefulWidget {
  final String vin;
  final String plate;
  final VoidCallback? onInsufficientBalance;

  const FullReportAction({
    super.key,
    required this.vin,
    required this.plate,
    this.onInsufficientBalance,
  });

  @override
  State<FullReportAction> createState() => _FullReportActionState();
}

class _FullReportActionState extends State<FullReportAction> {
  bool _loading = false;
  bool _pdfLoading = false;

  String _sectionLabel(String key) {
    const labels = {
      'owners': '👥 История регистрации и владельцы',
      'accidents': '🚨 ДТП',
      'restrictions': '⚖️ Ограничения и розыск',
      'pledge': '🔐 Залоги',
      'leasing': '📑 Лизинг',
      'wanted': '🔎 Розыск',
      'customs': '🛃 Таможенное оформление',
      'utilization': '♻️ Утилизационный сбор',
      'fines': '🚔 Штрафы',
      'gibdd_status': '🚗 Проверка ГИБДД',
      'mileage': '🛣️ История пробега',
      'technical_inspections': '🔧 Техосмотры',
      'insurance': '🛡️ Страхование',
      'taxi': '🚕 Использование в такси',
      'ads': '📸 История объявлений',
      'owners': 'История регистрации и владельцы',
      'accidents': 'ДТП',
      'restrictions': 'Ограничения и розыск',
      'pledge': 'Залоги',
      'leasing': 'Лизинг',
      'wanted': 'Розыск',
      'customs': 'Таможенное оформление',
      'utilization': 'Утилизационный сбор',
      'fines': 'Штрафы',
      'gibdd_status': 'Проверка ГИБДД',
      'mileage': 'История пробега',
      'technical_inspections': 'Техосмотры',
      'insurance': 'Страхование',
      'taxi': 'Использование в такси',
      'ads': 'История объявлений',
    };
    return labels[key] ?? key;
  }

  String _statusLabel(dynamic status) {
    switch (status) {
      case 'found':
        return 'Найдены сведения';
      case 'not_found':
        return 'Записей не найдено';
      case 'error':
        return 'Ошибка источника';
      case 'not_connected':
        return 'Источник не подключён';
      default:
        return 'Статус не определён';
    }
  }

  Color _statusColor(dynamic status) {
    switch (status) {
      case 'found':
        return Colors.orangeAccent;
      case 'not_found':
        return Colors.greenAccent;
      case 'error':
        return Colors.redAccent;
      default:
        return Colors.white60;
    }
  }

  String _fieldLabel(String key) {
    const labels = {
      'Date': 'Дата', 'DateString': 'Дата', 'date': 'Дата',
      'Probeg': 'Пробег', 'mileage': 'Пробег',
      'SourceName': 'Источник записи', 'Source': 'Источник',
      'ownerType': 'Тип владельца', 'OwnerType': 'Тип владельца',
      'startDate': 'Начало владения', 'endDate': 'Окончание владения',
      'DateStart': 'Начало владения', 'DateEnd': 'Окончание владения',
      'City': 'Город', 'Type': 'Тип записи', 'Description': 'Описание',
      'Number': 'Номер записи', 'vin': 'VIN', 'frame': 'Номер кузова',
      'num': 'Номер записи', 'marka': 'Марка', 'model': 'Модель', 'year': 'Год выпуска',
      'Distance': 'Пробег, км', 'distance': 'Пробег, км', 'Url': 'Ссылка на объявление',
      'SourceName': 'Источник объявления', 'source': 'Источник объявления',
      'hasDtp': 'Есть сведения о ДТП', 'accident': 'Происшествия',
      'hasRestrict': 'Есть ограничения', 'records': 'Записи',
      'zalog': 'Есть залог',
      'Country': 'Страна ввоза', 'CountryShort': 'Код страны',
      'ReleaseDate': 'Дата выпуска', 'MarkaModel': 'Марка и модель',
      'BodyNumber': 'Номер кузова',
      'marka': 'Марка', 'markaModel': 'Марка и модель',
      'engineVolume': 'Объём двигателя', 'enginePower': 'Мощность двигателя',
      'engineType': 'Тип двигателя', 'gearType': 'Привод',
      'transmission': 'Коробка передач', 'ownerShipPeriod': 'Периоды владения',
      'from': 'Начало периода', 'to': 'Окончание периода',
      'lastOperation': 'Регистрационное действие', 'region': 'Регион',
      'schemeUrl': 'Схема ДТП', 'divType': 'Орган, наложивший ограничение',
      'osnOgr': 'Основание ограничения',
      'vehicle_brandmodel': 'Марка и модель',
      'vehicle_releaseyear': 'Год выпуска',
      'vehicle_bodycolor': 'Цвет',
      'vehicle_enginepower': 'Мощность двигателя',
      'vehicle_enclosedvolume': 'Объём двигателя',
    };
    return labels[key] ?? key.replaceAll('_', ' ');
  }

  String _formatData(dynamic value) {
    if (value == null) return '';
    if (value is Map) {
      final rows = <String>[];
      for (final entry in value.entries) {
        final key = entry.key.toString();
        if (const {'requestTime', 'requestDate', 'hostname', 'registerToken', 'start', 'end', 'Task', 'StartRequest', 'CompleteRequest', 'RequestParams', 'num', 'mask', 'error', 'status'}.contains(key)) continue;
        final formatted = _formatData(entry.value);
        if (formatted.isNotEmpty) rows.add('${_fieldLabel(key)}: $formatted');
      }
      return rows.join('\n');
    }
    if (value is List) {
      return value.asMap().entries.map((entry) => '${entry.key + 1}. ${_formatData(entry.value)}').join('\n\n');
    }
    return value.toString();
  }
  String _findMileage(dynamic value) {
    const keys = {'probeg', 'mileage', 'odometer', 'mileage_km', 'run'};
    if (value is Map) {
      for (final entry in value.entries) {
        final key = entry.key.toString().toLowerCase();
        if (keys.contains(key) && entry.value != null) {
          final text = entry.value.toString().trim();
          if (text.isNotEmpty && text != '0') return text;
        }
      }
      for (final nested in value.values) {
        final found = _findMileage(nested);
        if (found.isNotEmpty) return found;
      }
    } else if (value is List) {
      for (final nested in value) {
        final found = _findMileage(nested);
        if (found.isNotEmpty) return found;
      }
    }
    return '';
  }

  List<String> _imageUrls(dynamic value) {
    final urls = <String>{};
    void visit(dynamic node) {
      if (node is Map) {
        for (final entry in node.entries) {
          final key = entry.key.toString().toLowerCase();
          final candidate = entry.value?.toString() ?? '';
          if ((key == 'url' || key == 'imageurl' || key == 'image_url') &&
              candidate.startsWith('https://')) urls.add(candidate);
          visit(entry.value);
        }
      } else if (node is List) {
        for (final item in node) { visit(item); }
      }
    }
    visit(value);
    return urls.take(12).toList();
  }

  Future<void> _showReport(Map<String, dynamic> result) async {
    final report = result['report'] is Map
        ? Map<String, dynamic>.from(result['report'] as Map)
        : <String, dynamic>{};
    final vehicle = report['vehicle'] is Map
        ? Map<String, dynamic>.from(report['vehicle'] as Map)
        : <String, dynamic>{};
    final sections = report['sections'] is Map
        ? Map<String, dynamic>.from(report['sections'] as Map)
        : <String, dynamic>{};

    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Полный отчёт AutoCheck'),
        content: SizedBox(
          width: 560,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  [
                    vehicle['make']?.toString(),
                    vehicle['model']?.toString(),
                    vehicle['year']?.toString(),
                  ].where((value) => value != null && value.isNotEmpty).join(' • ').isEmpty
                      ? 'Автомобиль: ${widget.vin.isNotEmpty ? widget.vin : widget.plate}'
                      : [
                          vehicle['make']?.toString(),
                          vehicle['model']?.toString(),
                          vehicle['year']?.toString(),
                        ].where((value) => value != null && value.isNotEmpty).join(' • '),
                  style: const TextStyle(fontWeight: FontWeight.bold),
                ),
                if (vehicle['vin'] != null) Text('VIN: ${vehicle["vin"]}'),
                if (vehicle['plate'] != null) Text('Госномер: ${vehicle["plate"]}'),
                if (vehicle['color'] != null) Text('Цвет: ${vehicle["color"]}'),
                if (vehicle['engine_volume'] != null) Text('Объём двигателя: ${vehicle["engine_volume"]} см³'),
                if (vehicle['engine_power'] != null) Text('Мощность двигателя: ${vehicle["engine_power"]} л.с.'),
                if (vehicle['engine_number'] != null) Text('Номер двигателя: ${vehicle["engine_number"]}'),
                if (vehicle['engine_type'] != null) Text('Тип двигателя: ${vehicle["engine_type"]}'),
                if (vehicle['gear_type'] != null) Text('Привод: ${vehicle["gear_type"]}'),
                if (vehicle['transmission'] != null) Text('Коробка передач: ${vehicle["transmission"]}'),
                if (vehicle['pts'] != null) Text('ПТС: ${vehicle["pts"]}'),
                if (vehicle['category'] != null) Text('Тип ТС: ${vehicle["category"]}'),
                const SizedBox(height: 8),
                const Text(
                  'Результаты ниже отражают только те сведения, которые вернули подключённые источники.',
                  style: TextStyle(color: Colors.white70, fontSize: 12),
                ),
                const SizedBox(height: 12),
                if (result['provider_pdf_url'] is String) ...[
                  const Text(
                    'Полный оригинальный отчёт сформирован Антиперекупом. В нём доступны подробные сведения, включая ДТП, залоги и пробег. Ниже можно открыть и сохранить исходный PDF.',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  ElevatedButton.icon(
                    onPressed: () async {
                      try {
                        await ReportPdfService.shareProviderPdf(
                          result['provider_pdf_url'].toString(),
                        );
                      } catch (error) {
                        if (mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(content: Text('Не удалось открыть оригинальный PDF: $error')),
                          );
                        }
                      }
                    },
                    icon: const Icon(Icons.picture_as_pdf),
                    label: const Text('Открыть оригинальный PDF'),
                  ),
                ]
                else if (sections.isEmpty)
                  const Text('Поставщик вернул отчёт, но разделы пока не удалось распознать.')
                else
                  ...sections.entries.map((entry) {
                    final section = entry.value is Map
                        ? Map<String, dynamic>.from(entry.value as Map)
                        : <String, dynamic>{};
                    final status = section['status'];
                    final data = section['data'];
                    return Card(
                      margin: const EdgeInsets.only(bottom: 8),
                      child: ExpansionTile(
                        tilePadding: const EdgeInsets.symmetric(horizontal: 12),
                        childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
                        title: Text(_sectionLabel(entry.key)),
                        subtitle: Text(
                          _statusLabel(status),
                          style: TextStyle(color: _statusColor(status), fontSize: 12),
                        ),
                        children: [
                          Align(
                            alignment: Alignment.centerLeft,
                            child: Text(
                              section['message']?.toString() ??
                                  'Дополнительная информация отсутствует.',
                              style: const TextStyle(color: Colors.white70, fontSize: 12),
                            ),
                          ),
                          if (entry.key == 'ads') ..._imageUrls(data).map((url) => Padding(
                            padding: const EdgeInsets.only(top: 8),
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(10),
                              child: Image.network(url, height: 150, fit: BoxFit.cover,
                                errorBuilder: (_, __, ___) => const SizedBox.shrink()),
                            ),
                          )),
                          if (data != null) ...[
                            const SizedBox(height: 8),
                            Align(
                              alignment: Alignment.centerLeft,
                              child: SelectableText(
                                _formatData(data),
                                style: const TextStyle(fontSize: 12),
                              ),
                            ),
                          ],
                        ],
                      ),
                    );
                  }),
                const SizedBox(height: 12),
                ElevatedButton.icon(
                  onPressed: () {
                    Navigator.pop(dialogContext);
                    final contractVehicle = <String, dynamic>{
                      ...vehicle,
                      'make': vehicle['make'] ?? '',
                      'model': vehicle['model'] ?? '',
                      'year': vehicle['year'] ?? '',
                      'category': vehicle['category'] ?? '',
                      'color': vehicle['color'] ?? '',
                      'body_number': vehicle['body_number'] ?? vehicle['frame'] ?? '',
                      'pts': vehicle['pts'] ?? '',
                      'mileage': _findMileage(sections),
                    };
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (_) => SaleContractScreen(
                          vehicle: contractVehicle,
                          plate: widget.plate,
                          vin: widget.vin,
                        ),
                      ),
                    );
                  },
                  icon: const Icon(Icons.description),
                  label: const Text('Составить договор купли-продажи'),
                ),
                const SizedBox(height: 8),
                Text(
                  'Списано проверок: 1. Остаток: ${(result['wallet'] is Map ? (result['wallet'] as Map)['total_checks'] : null) ?? 'не получен'}',
                  style: const TextStyle(color: Colors.white70, fontSize: 12),
                ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton.icon(
            onPressed: _pdfLoading ? null : () async {
              setState(() => _pdfLoading = true);
              try {
                await ReportPdfService.share(
                  plate: widget.plate,
                  vin: widget.vin,
                  result: result,
                );
              } catch (error) {
                if (mounted) {
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(content: Text('Не удалось сформировать PDF: $error')),
                  );
                }
              } finally {
                if (mounted) setState(() => _pdfLoading = false);
              }
            },
            icon: _pdfLoading
                ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.picture_as_pdf_outlined),
            label: Text(_pdfLoading ? 'Формируем PDF…' : 'Сохранить PDF'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('Закрыть'),
          ),
        ],
      ),
    );
  }

  Future<void> _requestReport() async {
    if (_loading) return;
    if (widget.vin.isEmpty && widget.plate.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Не найден VIN или госномер автомобиля')),
      );
      return;
    }
    setState(() => _loading = true);
    try {
      final result = await AuthApi.fullReport(
        vin: widget.vin.isEmpty ? null : widget.vin,
        plate: widget.plate.isEmpty ? null : widget.plate,
      );
      if (!mounted) return;
      await _showReport(result);
    } on AuthException catch (error) {
      if (!mounted) return;
      if (error.statusCode == 402 && widget.onInsufficientBalance != null) {
        widget.onInsufficientBalance!();
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Не удалось получить полный отчёт: $error')),
        );
      }
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Не удалось получить полный отчёт: $error')),
      );
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      color: const Color(0xFF17243A),
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Icon(Icons.verified_user_outlined, size: 38, color: Colors.lightBlueAccent),
            const SizedBox(height: 10),
            const Text(
              'Полный отчёт AutoCheck',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            const Text(
              'Расширенная история автомобиля: регистрация, ДТП, ограничения, залоги, пробег и другие доступные сведения.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white70),
            ),
            const SizedBox(height: 12),
            const Text(
              'Стоимость полного отчёта — 180 ₽. Для получения отчёта нужна одна проверка на балансе.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white54, fontSize: 12),
            ),
            const SizedBox(height: 14),
            ElevatedButton.icon(
              onPressed: _loading ? null : _requestReport,
              icon: _loading
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.description_outlined),
              label: Text(_loading ? 'Запрашиваем отчёт…' : 'Получить полный отчёт'),
            ),
            const SizedBox(height: 6),
            const Text(
              'Проверка списывается с баланса только после успешного получения непустого отчёта.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white54, fontSize: 11),
            ),
          ],
        ),
      ),
    );
  }
}
