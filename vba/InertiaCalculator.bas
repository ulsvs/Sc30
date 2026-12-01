Attribute VB_Name = "InertiaCalculator"
'===============================================================================
'  INERTIA CALCULATOR  (Kütle - Moment - CG - Atalet Hesabý)
'-------------------------------------------------------------------------------
'  Kullaným:
'    1) "InertiaSablonOlustur" makrosunu çalýþtýr -> "Inertia" sayfasý açýlýr.
'    2) Satýr 2'den itibaren A:E sütunlarýna gir:
'         A: Component   B: Mass   C: CGx   D: CGy   E: CGz
'    3) "InertiaHesapla" makrosunu çalýþtýr.
'
'  Komponent bazýnda (orijine göre, nokta kütle + paralel eksen teoremi):
'    Mx  = m*x        My  = m*y        Mz  = m*z
'    Ixx = m*(y^2+z^2)   Iyy = m*(x^2+z^2)   Izz = m*(x^2+y^2)
'    Ixy = m*x*y         Ixz = m*x*z         Iyz = m*y*z
'
'  Toplam (sistem CG'sine taþýnmýþ, paralel eksen teoremi):
'    CGx = SUM(Mx)/M ,  CGy = SUM(My)/M ,  CGz = SUM(Mz)/M
'    IoxG = SUM(Ixx) - M*(CGy^2 + CGz^2)
'    IoyG = SUM(Iyy) - M*(CGx^2 + CGz^2)
'    IozG = SUM(Izz) - M*(CGx^2 + CGy^2)
'    IxyG = SUM(Ixy) - M*CGx*CGy
'    IxzG = SUM(Ixz) - M*CGx*CGz
'    IyzG = SUM(Iyz) - M*CGy*CGz
'
'  Not: Çarpým ataletleri (Ixy, Ixz, Iyz) +SUM(m*x*y) iþaret kuralýyla verilir.
'       Tensör (-) iþaret kuralý isteniyorsa PRODUCT_SIGN = -1 yapýn.
'===============================================================================
Option Explicit

Private Const SHEET_NAME As String = "Inertia"
Private Const FIRST_ROW As Long = 2
Private Const PRODUCT_SIGN As Double = 1   ' -1 => tensör iþaret kuralý

' Sütun numaralarý
Private Const C_NAME As Long = 1
Private Const C_MASS As Long = 2
Private Const C_X As Long = 3
Private Const C_Y As Long = 4
Private Const C_Z As Long = 5
Private Const C_MX As Long = 6
Private Const C_MY As Long = 7
Private Const C_MZ As Long = 8
Private Const C_IXX As Long = 9
Private Const C_IYY As Long = 10
Private Const C_IZZ As Long = 11
Private Const C_IXY As Long = 12
Private Const C_IXZ As Long = 13
Private Const C_IYZ As Long = 14

'-------------------------------------------------------------------------------
' Giriþ þablonunu oluþturur
'-------------------------------------------------------------------------------
Public Sub InertiaSablonOlustur()
    Dim ws As Worksheet
    Set ws = GetOrCreateSheet(SHEET_NAME)

    Dim headers As Variant
    headers = Array("Component", "Mass", "CGx", "CGy", "CGz", _
                    "Mx", "My", "Mz", _
                    "Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz")

    With ws
        .Range(.Cells(1, 1), .Cells(1, 14)).Value = headers
        With .Range(.Cells(1, 1), .Cells(1, 14))
            .Font.Bold = True
            .HorizontalAlignment = xlCenter
            .Borders.LineStyle = xlContinuous
        End With
        .Range(.Cells(1, 1), .Cells(1, 5)).Interior.Color = RGB(255, 242, 204)   ' giriþ
        .Range(.Cells(1, 6), .Cells(1, 14)).Interior.Color = RGB(221, 235, 247)  ' hesap
        .Columns("A").ColumnWidth = 22
        .Columns("B:N").ColumnWidth = 13
    End With

    ' Görsel ayarlar: hata verirse atla (gizli kitap, korumalý sayfa vb.)
    On Error Resume Next
    ws.Activate
    ws.Range("A2").Select
    ActiveWindow.FreezePanes = False
    ActiveWindow.FreezePanes = True
    On Error GoTo 0

    MsgBox "Þablon hazýr. A:E sütunlarýna Component, Mass, CGx, CGy, CGz girip " & _
           "'InertiaHesapla' makrosunu çalýþtýrýn.", vbInformation
End Sub

'-------------------------------------------------------------------------------
' Ana hesaplama
'-------------------------------------------------------------------------------
Public Sub InertiaHesapla()
    Dim ws As Worksheet
    On Error Resume Next
    Set ws = ActiveWorkbook.Worksheets(SHEET_NAME)
    On Error GoTo 0
    If ws Is Nothing Then Set ws = ActiveSheet

    Application.ScreenUpdating = False

    ' Önceki toplam bloðunu temizle (komponent satýrlarý korunur)
    Dim lastRow As Long
    lastRow = LastComponentRow(ws)
    ClearBelow ws, lastRow + 1

    If lastRow < FIRST_ROW Then
        Application.ScreenUpdating = True
        MsgBox "Komponent verisi bulunamadý (satýr " & FIRST_ROW & "'den itibaren A:E).", vbExclamation
        Exit Sub
    End If

    Dim r As Long, m As Double, x As Double, y As Double, z As Double
    Dim sM As Double, sMx As Double, sMy As Double, sMz As Double
    Dim sIxx As Double, sIyy As Double, sIzz As Double
    Dim sIxy As Double, sIxz As Double, sIyz As Double
    Dim ixx As Double, iyy As Double, izz As Double
    Dim ixy As Double, ixz As Double, iyz As Double

    For r = FIRST_ROW To lastRow
        If Trim$(CStr(ws.Cells(r, C_NAME).Value)) <> "" Or Trim$(CStr(ws.Cells(r, C_MASS).Value)) <> "" Then
            If Not (IsNumeric(ws.Cells(r, C_MASS).Value) And IsNumeric(ws.Cells(r, C_X).Value) _
                    And IsNumeric(ws.Cells(r, C_Y).Value) And IsNumeric(ws.Cells(r, C_Z).Value)) Then
                Application.ScreenUpdating = True
                MsgBox "Satýr " & r & ": Mass/CGx/CGy/CGz sayýsal olmalý.", vbCritical
                Exit Sub
            End If

            m = CDbl(Val0(ws.Cells(r, C_MASS).Value))
            x = CDbl(Val0(ws.Cells(r, C_X).Value))
            y = CDbl(Val0(ws.Cells(r, C_Y).Value))
            z = CDbl(Val0(ws.Cells(r, C_Z).Value))

            ' Momentler
            ws.Cells(r, C_MX).Value = m * x
            ws.Cells(r, C_MY).Value = m * y
            ws.Cells(r, C_MZ).Value = m * z

            ' Orijine göre ataletler (paralel eksen: nokta kütle için I = m*d^2)
            ixx = m * (y * y + z * z)
            iyy = m * (x * x + z * z)
            izz = m * (x * x + y * y)
            ixy = PRODUCT_SIGN * m * x * y
            ixz = PRODUCT_SIGN * m * x * z
            iyz = PRODUCT_SIGN * m * y * z

            ws.Cells(r, C_IXX).Value = ixx
            ws.Cells(r, C_IYY).Value = iyy
            ws.Cells(r, C_IZZ).Value = izz
            ws.Cells(r, C_IXY).Value = ixy
            ws.Cells(r, C_IXZ).Value = ixz
            ws.Cells(r, C_IYZ).Value = iyz

            ' Toplamlar
            sM = sM + m
            sMx = sMx + m * x: sMy = sMy + m * y: sMz = sMz + m * z
            sIxx = sIxx + ixx: sIyy = sIyy + iyy: sIzz = sIzz + izz
            sIxy = sIxy + ixy: sIxz = sIxz + ixz: sIyz = sIyz + iyz
        End If
    Next r

    If sM = 0 Then
        Application.ScreenUpdating = True
        MsgBox "Toplam kütle sýfýr; CG hesaplanamaz.", vbCritical
        Exit Sub
    End If

    ' Sistem CG
    Dim cgx As Double, cgy As Double, cgz As Double
    cgx = sMx / sM: cgy = sMy / sM: cgz = sMz / sM

    ' Paralel eksen teoremi ile sistem CG'sine taþýma
    Dim IoxG As Double, IoyG As Double, IozG As Double
    Dim IxyG As Double, IxzG As Double, IyzG As Double
    IoxG = sIxx - sM * (cgy * cgy + cgz * cgz)
    IoyG = sIyy - sM * (cgx * cgx + cgz * cgz)
    IozG = sIzz - sM * (cgx * cgx + cgy * cgy)
    IxyG = sIxy - PRODUCT_SIGN * sM * cgx * cgy
    IxzG = sIxz - PRODUCT_SIGN * sM * cgx * cgz
    IyzG = sIyz - PRODUCT_SIGN * sM * cgy * cgz

    ' ---- Sonuç bloðu ----
    Dim t As Long
    t = lastRow + 1

    ' TOTAL satýrý (tablo sütunlarýyla hizalý, orijine göre)
    With ws
        .Cells(t, C_NAME).Value = "TOTAL (orijine göre)"
        .Cells(t, C_MASS).Value = sM
        .Cells(t, C_X).Value = cgx
        .Cells(t, C_Y).Value = cgy
        .Cells(t, C_Z).Value = cgz
        .Cells(t, C_MX).Value = sMx
        .Cells(t, C_MY).Value = sMy
        .Cells(t, C_MZ).Value = sMz
        .Cells(t, C_IXX).Value = sIxx
        .Cells(t, C_IYY).Value = sIyy
        .Cells(t, C_IZZ).Value = sIzz
        .Cells(t, C_IXY).Value = sIxy
        .Cells(t, C_IXZ).Value = sIxz
        .Cells(t, C_IYZ).Value = sIyz
        With .Range(.Cells(t, 1), .Cells(t, 14))
            .Font.Bold = True
            .Interior.Color = RGB(226, 239, 218)
            .Borders(xlEdgeTop).Weight = xlMedium
        End With
    End With

    ' Özet blok
    Dim s As Long
    s = t + 2
    With ws
        .Cells(s, 1).Value = "ÖZET"
        .Cells(s, 1).Font.Bold = True

        WriteKV ws, s + 1, "Total Mass", sM
        WriteKV ws, s + 2, "Total Mx", sMx
        WriteKV ws, s + 3, "Total My", sMy
        WriteKV ws, s + 4, "Total Mz", sMz
        WriteKV ws, s + 5, "CGx", cgx
        WriteKV ws, s + 6, "CGy", cgy
        WriteKV ws, s + 7, "CGz", cgz

        .Cells(s, 4).Value = "CG'ye göre atalet (paralel eksen)"
        .Cells(s, 4).Font.Bold = True
        WriteKV ws, s + 1, "IoxG", IoxG, 4
        WriteKV ws, s + 2, "IoyG", IoyG, 4
        WriteKV ws, s + 3, "IozG", IozG, 4
        WriteKV ws, s + 4, "IxyG", IxyG, 4
        WriteKV ws, s + 5, "IxzG", IxzG, 4
        WriteKV ws, s + 6, "IyzG", IyzG, 4

        .Range(.Cells(s + 1, 1), .Cells(s + 7, 2)).Borders.LineStyle = xlContinuous
        .Range(.Cells(s + 1, 4), .Cells(s + 6, 5)).Borders.LineStyle = xlContinuous
        .Range(.Cells(s + 1, 4), .Cells(s + 6, 5)).Interior.Color = RGB(252, 228, 214)

        ' Sayý formatý
        .Range(.Cells(FIRST_ROW, C_MASS), .Cells(t, C_IYZ)).NumberFormat = "0.0000"
        .Range(.Cells(s + 1, 2), .Cells(s + 7, 2)).NumberFormat = "0.0000"
        .Range(.Cells(s + 1, 5), .Cells(s + 6, 5)).NumberFormat = "0.0000"
    End With

    Application.ScreenUpdating = True
    MsgBox "Hesap tamamlandý." & vbCrLf & _
           "Toplam kütle: " & Format(sM, "0.0000") & vbCrLf & _
           "CG: (" & Format(cgx, "0.0000") & ", " & Format(cgy, "0.0000") & ", " & Format(cgz, "0.0000") & ")", _
           vbInformation
End Sub

'===============================================================================
' Yardýmcýlar
'===============================================================================
Private Function GetOrCreateSheet(ByVal nm As String) As Worksheet
    On Error Resume Next
    Set GetOrCreateSheet = ActiveWorkbook.Worksheets(nm)
    On Error GoTo 0
    If GetOrCreateSheet Is Nothing Then
        Set GetOrCreateSheet = ActiveWorkbook.Worksheets.Add(After:=ActiveWorkbook.Worksheets(ActiveWorkbook.Worksheets.Count))
        GetOrCreateSheet.Name = nm
    End If
End Function

' Son komponent satýrý: A sütununda "TOTAL" görülene ya da boþ satýra kadar
Private Function LastComponentRow(ws As Worksheet) As Long
    Dim r As Long
    r = FIRST_ROW
    Do While Trim$(CStr(ws.Cells(r, C_NAME).Value)) <> "" Or Trim$(CStr(ws.Cells(r, C_MASS).Value)) <> ""
        If UCase$(Left$(Trim$(CStr(ws.Cells(r, C_NAME).Value)), 5)) = "TOTAL" Then Exit Do
        r = r + 1
    Loop
    LastComponentRow = r - 1
End Function

' Önceki hesap sonuçlarýný (toplam + özet) temizler
Private Sub ClearBelow(ws As Worksheet, ByVal startRow As Long)
    Dim lr As Long
    lr = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row
    If ws.Cells(ws.Rows.Count, 4).End(xlUp).Row > lr Then lr = ws.Cells(ws.Rows.Count, 4).End(xlUp).Row
    If lr >= startRow Then
        With ws.Range(ws.Cells(startRow, 1), ws.Cells(lr + 1, 14))
            .Clear
        End With
    End If
End Sub

Private Sub WriteKV(ws As Worksheet, ByVal r As Long, ByVal key As String, ByVal v As Double, Optional ByVal col As Long = 1)
    ws.Cells(r, col).Value = key
    ws.Cells(r, col).Font.Bold = True
    ws.Cells(r, col + 1).Value = v
End Sub

Private Function Val0(ByVal v As Variant) As Double
    If IsEmpty(v) Or Trim$(CStr(v)) = "" Then
        Val0 = 0
    Else
        Val0 = CDbl(v)
    End If
End Function
