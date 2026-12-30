import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'package:printing/printing.dart';

class SaleContractScreen extends StatefulWidget {
  final Map<String, dynamic> vehicle;
  final String plate;
  final String vin;

  const SaleContractScreen({
    super.key,
    required this.vehicle,
    required this.plate,
    required this.vin,
  });

  @override
  State<SaleContractScreen> createState() => _SaleContractScreenState();
}

class _SaleContractScreenState extends State<SaleContractScreen> {
  final _cityController = TextEditingController();
  final _priceController = TextEditingController();
  bool _isPreparing = false;

  String _vehicleValue(String key) {
    final value = widget.vehicle[key]?.toString().trim();
    return value == null || value.isEmpty || value == 'null' ? '' : value;
  }

  @override
  void dispose() {
    _cityController.dispose();
    _priceController.dispose();
    super.dispose();
  }

  Future<Uint8List> _preparePdfBytes() async {
    final regular = await PdfGoogleFonts.notoSansRegular();
    final bold = await PdfGoogleFonts.notoSansBold();
    return _buildPdf(regular, bold).save();
  }

  Future<void> _printContract() async {
    if (_isPreparing) return;
    setState(() => _isPreparing = true);

    try {
      final bytes = await _preparePdfBytes();
      await Printing.layoutPdf(
        onLayout: (_) async => bytes,
        name: 'AutoCheck_DKP.pdf',
        format: PdfPageFormat.a4,
      );
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Не удалось подготовить документ: $error')),
        );
      }
    } finally {
      if (mounted) setState(() => _isPreparing = false);
    }
  }

  Future<void> _shareContract() async {
    if (_isPreparing) return;
    setState(() => _isPreparing = true);

    try {
      final bytes = await _preparePdfBytes();
      await Printing.sharePdf(
        bytes: bytes,
        filename: 'AutoCheck_DKP.pdf',
      );
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Не удалось подготовить PDF для отправки: $error')),
        );
      }
    } finally {
      if (mounted) setState(() => _isPreparing = false);
    }
  }

  pw.Document _buildPdf(pw.Font regular, pw.Font bold) {
    final pdf = pw.Document();
    final city = _cityController.text.trim();
    final price = _priceController.text.trim();
    final make = _vehicleValue('make');
    final model = _vehicleValue('model');
    final year = _vehicleValue('year');
    final category = _vehicleValue('category');
    final color = _vehicleValue('color');
    final bodyNumber = _vehicleValue('body_number');
    final pts = _vehicleValue('pts');
    final mileage = _vehicleValue('mileage');
    final vehicleName = [make, model].where((v) => v.isNotEmpty).join(' ');
    final carName = vehicleName.isEmpty ? '____________________________' : vehicleName;

    pw.Widget line(String label, {String value = '', double height = 22}) {
      return pw.Padding(
        padding: const pw.EdgeInsets.only(bottom: 5),
        child: pw.Row(
          crossAxisAlignment: pw.CrossAxisAlignment.end,
          children: [
            pw.Text('$label: ', style: pw.TextStyle(font: regular, fontSize: 9)),
            pw.Expanded(
              child: pw.Container(
                height: height,
                alignment: pw.Alignment.bottomLeft,
                decoration: const pw.BoxDecoration(
                  border: pw.Border(bottom: pw.BorderSide(color: PdfColors.black, width: 0.6)),
                ),
                padding: const pw.EdgeInsets.only(bottom: 2),
                child: value.isEmpty
                    ? pw.SizedBox()
                    : pw.Text(value, style: pw.TextStyle(font: regular, fontSize: 9)),
              ),
            ),
          ],
        ),
      );
    }

    pw.Widget paragraph(String text) => pw.Padding(
      padding: const pw.EdgeInsets.only(bottom: 7),
      child: pw.Text(text, style: pw.TextStyle(font: regular, fontSize: 9, lineSpacing: 2)),
    );

    pw.Widget sectionTitle(String text) => pw.Padding(
      padding: const pw.EdgeInsets.only(top: 7, bottom: 5),
      child: pw.Text(text, style: pw.TextStyle(font: bold, fontSize: 10)),
    );

    pdf.addPage(
      pw.Page(
        pageFormat: PdfPageFormat.a4,
        margin: const pw.EdgeInsets.fromLTRB(38, 32, 38, 30),
        theme: pw.ThemeData.withFont(base: regular, bold: bold),
        build: (context) => pw.Column(
          crossAxisAlignment: pw.CrossAxisAlignment.stretch,
          children: [
            pw.Text('ДОГОВОР КУПЛИ-ПРОДАЖИ', textAlign: pw.TextAlign.center,
              style: pw.TextStyle(font: bold, fontSize: 15)),
            pw.Text('транспортного средства', textAlign: pw.TextAlign.center,
              style: pw.TextStyle(font: regular, fontSize: 10)),
            pw.SizedBox(height: 12),
            pw.Row(children: [
              pw.Expanded(child: pw.Text(city.isEmpty ? 'г. __________________________' : 'г. $city',
                style: pw.TextStyle(font: regular, fontSize: 9))),
              pw.Text('«____» __________ 20____ г.',
                style: pw.TextStyle(font: regular, fontSize: 9)),
            ]),
            sectionTitle('1. СТОРОНЫ ДОГОВОРА'),
            paragraph('Гражданин(ка), именуемый(ая) в дальнейшем «Продавец», с одной стороны, и гражданин(ка), именуемый(ая) в дальнейшем «Покупатель», с другой стороны, заключили настоящий договор о нижеследующем:'),
            line('Продавец (ФИО)', height: 20),
            line('Паспорт: серия, номер', height: 20),
            line('Кем и когда выдан', height: 20),
            line('Адрес регистрации', height: 20),
            pw.SizedBox(height: 4),
            line('Покупатель (ФИО)', height: 20),
            line('Паспорт: серия, номер', height: 20),
            line('Кем и когда выдан', height: 20),
            line('Адрес регистрации', height: 20),
            sectionTitle('2. ПРЕДМЕТ ДОГОВОРА'),
            paragraph('Продавец обязуется передать в собственность Покупателя, а Покупатель обязуется принять и оплатить следующее транспортное средство:'),
            line('Марка, модель', value: carName, height: 18),
            line('Год выпуска', value: year, height: 18),
            line('VIN', value: widget.vin, height: 18),
            line('Государственный регистрационный знак', value: widget.plate, height: 18),
            line('Категория / тип', value: category, height: 18),
            line('Номер кузова / шасси (если имеется)', value: bodyNumber, height: 18),
            line('Цвет', value: color, height: 18),
            line('ПТС / ЭПТС, СТС (серия, номер)', value: pts, height: 18),
            line('Документ, подтверждающий право собственности продавца', height: 18),
            sectionTitle('3. ЦЕНА И ПОРЯДОК РАСЧЁТОВ'),
            paragraph('Цена транспортного средства составляет:'),
            line('Сумма цифрами, руб.', value: price, height: 20),
            line('Сумма прописью', height: 20),
            paragraph('Расчёт произведён / будет произведён следующим образом (наличными, переводом или иным согласованным способом):'),
            line('Порядок и дата расчёта', height: 20),
            sectionTitle('4. ПЕРЕДАЧА АВТОМОБИЛЯ И ЗАВЕРЕНИЯ СТОРОН'),
            paragraph('Автомобиль передаётся Покупателю в состоянии, осмотренном им до подписания договора. Стороны указывают известные им особенности и недостатки автомобиля в акте приёма-передачи либо ниже:'),
            line('Известные недостатки / особые условия', height: 22),
            paragraph('Продавец подтверждает, что на дату подписания договора является собственником автомобиля и сообщает Покупателю обо всех известных ему ограничениях и обременениях. Покупатель подтверждает, что осмотрел автомобиль и согласен принять его на условиях настоящего договора.'),
            line('Дата и место фактической передачи', height: 18),
            sectionTitle('5. ЗАКЛЮЧИТЕЛЬНЫЕ ПОЛОЖЕНИЯ'),
            paragraph('Договор составлен в трёх экземплярах, имеющих одинаковую юридическую силу: по одному для каждой стороны и один для регистрационного подразделения. Изменения и дополнения оформляются в письменной форме и подписываются обеими сторонами.'),
            pw.SizedBox(height: 5),
            pw.Row(children: [
              pw.Expanded(child: pw.Text('Продавец: __________________________', style: pw.TextStyle(font: regular, fontSize: 9))),
              pw.Expanded(child: pw.Text('Покупатель: ________________________', style: pw.TextStyle(font: regular, fontSize: 9))),
            ]),
            pw.Spacer(),
            pw.Text('Шаблон AutoCheck. Перед подписанием проверьте все сведения и заполните незаполненные поля.',
              textAlign: pw.TextAlign.center, style: pw.TextStyle(font: regular, fontSize: 7, color: PdfColors.grey700)),
          ],
        ),
      ),
    );

    pdf.addPage(
      pw.Page(
        pageFormat: PdfPageFormat.a4,
        margin: const pw.EdgeInsets.fromLTRB(42, 42, 42, 38),
        theme: pw.ThemeData.withFont(base: regular, bold: bold),
        build: (context) => pw.Column(
          crossAxisAlignment: pw.CrossAxisAlignment.stretch,
          children: [
            pw.Text('АКТ ПРИЁМА-ПЕРЕДАЧИ', textAlign: pw.TextAlign.center,
              style: pw.TextStyle(font: bold, fontSize: 15)),
            pw.Text('транспортного средства к договору купли-продажи',
              textAlign: pw.TextAlign.center, style: pw.TextStyle(font: regular, fontSize: 9)),
            pw.SizedBox(height: 20),
            pw.Row(children: [
              pw.Expanded(child: pw.Text(city.isEmpty ? 'г. __________________________' : 'г. $city',
                style: pw.TextStyle(font: regular, fontSize: 9))),
              pw.Text('«____» __________ 20____ г.',
                style: pw.TextStyle(font: regular, fontSize: 9)),
            ]),
            pw.SizedBox(height: 12),
            paragraph('Мы, нижеподписавшиеся Продавец и Покупатель, подтверждаем, что Продавец передал, а Покупатель принял указанное ниже транспортное средство:'),
            line('Марка, модель', value: carName, height: 23),
            line('Год выпуска', value: year, height: 23),
            line('VIN', value: widget.vin, height: 23),
            line('Государственный номер', value: widget.plate, height: 23),
            line('Цвет', height: 23),
            sectionTitle('Переданные документы и принадлежности'),
            line('ПТС / сведения об ЭПТС', height: 24),
            line('Свидетельство о регистрации (СТС)', height: 24),
            line('Количество комплектов ключей', height: 24),
            line('Дополнительно передано', height: 24),
            sectionTitle('Состояние автомобиля на момент передачи'),
            paragraph('Показания одометра: ${mileage.isEmpty ? '__________________' : mileage} км. Уровень топлива: __________________.'),
            paragraph('Замечания Покупателя к состоянию автомобиля / отсутствие замечаний:'),
            line('', height: 32),
            line('', height: 32),
            paragraph('Автомобиль и перечисленные принадлежности переданы. Стороны подтверждают факт передачи и получения автомобиля.'),
            pw.SizedBox(height: 25),
            line('Продавец (ФИО, подпись)', height: 28),
            line('Покупатель (ФИО, подпись)', height: 28),
            pw.Spacer(),
            pw.Text('Акт является приложением к договору купли-продажи автомобиля.',
              textAlign: pw.TextAlign.center, style: pw.TextStyle(font: regular, fontSize: 8, color: PdfColors.grey700)),
          ],
        ),
      ),
    );

    return pdf;
  }

  @override
  Widget build(BuildContext context) {
    final make = _vehicleValue('make');
    final model = _vehicleValue('model');
    final year = _vehicleValue('year');
    final vehicleName = [make, model].where((v) => v.isNotEmpty).join(' ');

    return Scaffold(
      appBar: AppBar(title: const Text('Договор купли-продажи')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          const Icon(Icons.description_outlined, size: 62, color: Colors.blue),
          const SizedBox(height: 12),
          const Text(
            'Подготовка договора',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 23, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 8),
          const Text(
            'Данные автомобиля перенесены из отчёта. Паспортные данные продавца и покупателя не нужно вводить в приложение — их можно вписать от руки после печати.',
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: 22),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Данные автомобиля', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 17)),
                  const Divider(height: 20),
                  _vehicleRow('Марка и модель', vehicleName),
                  _vehicleRow('Год выпуска', year),
                  _vehicleRow('VIN', widget.vin),
                  _vehicleRow('Госномер', widget.plate),
                  _vehicleRow('Категория', _vehicleValue('category')),
                  _vehicleRow('Цвет', _vehicleValue('color')),
                  _vehicleRow('Номер кузова', _vehicleValue('body_number')),
                  _vehicleRow('ПТС / ЭПТС', _vehicleValue('pts')),
                  _vehicleRow('Пробег, км', _vehicleValue('mileage')),
                ],
              ),
            ),
          ),
          const SizedBox(height: 18),
          TextField(
            controller: _cityController,
            textCapitalization: TextCapitalization.words,
            decoration: const InputDecoration(
              labelText: 'Город составления договора (необязательно)',
              prefixIcon: Icon(Icons.location_city),
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 14),
          TextField(
            controller: _priceController,
            keyboardType: TextInputType.number,
            decoration: const InputDecoration(
              labelText: 'Стоимость автомобиля в рублях (необязательно)',
              prefixIcon: Icon(Icons.currency_ruble),
              border: OutlineInputBorder(),
              helperText: 'Если оставить пустым, сумму можно вписать вручную после печати.',
            ),
          ),
          const SizedBox(height: 18),
          Card(
            color: Colors.blue.withValues(alpha: 0.10),
            child: const Padding(
              padding: EdgeInsets.all(14),
              child: Text(
                'PDF будет состоять из двух страниц: договор купли-продажи и акт приёма-передачи. Перед подписанием внимательно проверьте данные и заполните все пустые поля.',
              ),
            ),
          ),
          const SizedBox(height: 18),
          SizedBox(
            height: 54,
            child: ElevatedButton.icon(
              onPressed: _isPreparing ? null : _printContract,
              icon: _isPreparing
                  ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.print),
              label: Text(_isPreparing ? 'Подготавливаем документ...' : 'Сформировать PDF и распечатать'),
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 54,
            child: OutlinedButton.icon(
              onPressed: _isPreparing ? null : _shareContract,
              icon: const Icon(Icons.share_outlined),
              label: const Text('Сохранить или отправить PDF'),
            ),
          ),
        ],
      ),
    );
  }

  Widget _vehicleRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 112, child: Text(label, style: const TextStyle(color: Colors.white60))),
          Expanded(child: Text(value.isEmpty ? 'Не указано' : value)),
        ],
      ),
    );
  }
}
